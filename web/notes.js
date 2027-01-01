/* Zivo Notes studio: YouTube/PDF/text to editable handwritten notes with PNG/PDF export. */
(function () {
  'use strict';

  var STYLES = [
    ['student', 'Student', 'Bradley Hand, Segoe Print, Chalkboard SE, Comic Sans MS, cursive', 66, 40, 30, 1.55, '#1c2d4d', '#0f4aa8', '#ffe38a', 600, 400],
    ['digital', 'Digital', 'Avenir Next, Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif', 54, 34, 26, 1.58, '#222733', '#1d4ed8', '#dbeafe', 700, 400],
    ['casual', 'Casual', 'Chalkboard SE, Marker Felt, Comic Sans MS, Segoe Print, cursive', 64, 40, 29, 1.58, '#203045', '#1758b8', '#ffd9a8', 600, 400],
    ['exam', 'Exam', 'Noteworthy, Chalkboard SE, Comic Sans MS, cursive', 58, 36, 28, 1.5, '#1a2235', '#15346f', '#ffd4cf', 700, 400],
    ['sketchy', 'Sketchy', 'Marker Felt, Bradley Hand, Comic Sans MS, cursive', 68, 42, 30, 1.55, '#1e2735', '#b44212', '#ffdca6', 600, 400],
    ['formal', 'Formal', 'Snell Roundhand, Apple Chancery, Segoe Script, Brush Script MT, cursive', 72, 42, 31, 1.6, '#16254a', '#1e3a8a', '#dbeafe', 600, 400],
    ['bubbly', 'Bubbly', 'Chalkboard SE, Comic Sans MS, Segoe Print, cursive', 68, 40, 30, 1.58, '#29203d', '#6d3bd1', '#f2d4ff', 600, 400],
    ['minimal', 'Minimal', 'Noteworthy, Segoe Print, Bradley Hand, cursive', 54, 33, 26, 1.6, '#252a32', '#334155', '#e2e8f0', 600, 400],
    ['student-pro', 'Student Pro', 'Segoe Print, Bradley Hand, Chalkboard SE, Comic Sans MS, cursive', 62, 38, 29, 1.58, '#172b4d', '#0c4a9c', '#cfe8ff', 650, 400],
    ['exam-ready', 'Exam Ready', 'Noteworthy, Chalkboard SE, Comic Sans MS, cursive', 60, 37, 29, 1.5, '#13203a', '#123a7a', '#ffd4cf', 700, 400],
    ['casual-flow', 'Casual Flow', 'Chalkboard SE, Marker Felt, Comic Sans MS, Segoe Print, cursive', 64, 40, 29, 1.58, '#1f3046', '#155db5', '#ffd9a8', 600, 400],
    ['idea-sketch', 'Idea Sketch', 'Marker Felt, Bradley Hand, Chalkboard SE, cursive', 68, 42, 30, 1.55, '#1e2735', '#b44212', '#ffdca6', 600, 400],
    ['clean-digital', 'Clean Digital', 'Avenir Next, Segoe UI, -apple-system, BlinkMacSystemFont, Helvetica Neue, Arial, sans-serif', 54, 34, 26, 1.58, '#1f2430', '#1250b5', '#d7e8ff', 700, 400],
    ['marker', 'Marker', 'Marker Felt, Chalkboard SE, Comic Sans MS, cursive', 70, 44, 32, 1.55, '#202b3a', '#0f5a6b', '#bdeee9', 700, 400],
    ['typewriter', 'Typewriter', 'American Typewriter, Courier New, Courier, monospace', 54, 36, 27, 1.62, '#232a2f', '#1f3d5c', '#ffe8a3', 600, 400],
    ['script', 'Script', 'Snell Roundhand, Apple Chancery, Segoe Script, Brush Script MT, cursive', 72, 44, 32, 1.62, '#262044', '#5a2ca0', '#ecd8ff', 700, 400]
  ];
  var STYLE_MAP = {};
  STYLES.forEach(function (s) {
    STYLE_MAP[s[0]] = { id: s[0], label: s[1], family: s[2], title: s[3], heading: s[4], body: s[5], line: s[6], ink: s[7], head: s[8], accent: s[9], titleWeight: s[10], bodyWeight: s[11] };
  });
  var PAPERS = [
    ['ruled', 'Ruled'], ['grid', 'Grid'], ['dotted', 'Dotted'], ['cornell', 'Cornell'],
    ['legal', 'Legal pad'], ['blank', 'Blank'], ['two-column', 'Two column'], ['kraft', 'Kraft']
  ];
  var PAPER_MAP = {
    ruled: { id: 'ruled', bg: '#fffdf7', line: 'rgba(110,143,190,0.25)', margin: 'rgba(225,105,100,0.38)', marginX: 92, lineGap: 43, leftPad: 118, rightPad: 86, topPad: 94, bottomPad: 96 },
    grid: { id: 'grid', bg: '#fbfcff', grid: 'rgba(137,160,203,0.22)', gridSize: 38, leftPad: 84, rightPad: 84, topPad: 90, bottomPad: 92 },
    dotted: { id: 'dotted', bg: '#fffdf8', dot: 'rgba(113,132,163,0.42)', dotStep: 38, leftPad: 84, rightPad: 84, topPad: 90, bottomPad: 92 },
    cornell: { id: 'cornell', bg: '#fffdf8', line: 'rgba(110,143,190,0.25)', margin: 'rgba(218,108,100,0.45)', cueW: 0.27, lineGap: 43, rightPad: 86, topPad: 94, bottomPad: 96 },
    legal: { id: 'legal', bg: '#fff8c9', line: 'rgba(101,134,188,0.27)', margin: 'rgba(222,95,95,0.46)', marginX: 92, lineGap: 43, leftPad: 118, rightPad: 86, topPad: 94, bottomPad: 96 },
    blank: { id: 'blank', bg: '#fffdf8', leftPad: 92, rightPad: 88, topPad: 96, bottomPad: 96 },
    'two-column': { id: 'two-column', bg: '#fffdfa', line: 'rgba(210,215,228,0.4)', lineGap: 43, columns: 2, colGap: 48, leftPad: 84, rightPad: 84, topPad: 90, bottomPad: 92 },
    kraft: { id: 'kraft', bg: '#ead8b5', line: 'rgba(111,84,49,0.24)', lineGap: 43, leftPad: 94, rightPad: 86, topPad: 94, bottomPad: 96, ink: '#2b2218', head: '#4b3b25', accent: '#f6e49c' }
  };
  var MODES = [
    ['quick', 'Quick', 'Short recall points'],
    ['detailed', 'Detailed', 'Explained with context'],
    ['exam', 'Exam', 'Tight, answer-ready']
  ];
  var KINDS = [
    ['notes', 'Study notes', 'Organized notebook page'],
    ['revision', 'Revision sheet', 'Dense one-page recall'],
    ['flashcards', 'Flashcards', 'Q/A and fill-in-the-blank cards'],
    ['quiz', 'Quiz', 'Multiple choice practice']
  ];
  var KIND_INFO = {
    notes: { label: 'Study notes', source: 'Handwritten notes', prompt: 'notes' },
    revision: { label: 'Revision sheet', source: 'Revision sheet', prompt: 'revision sheet' },
    flashcards: { label: 'Flashcards', source: 'Flashcards', prompt: 'flashcards' },
    quiz: { label: 'Quiz', source: 'Quiz', prompt: 'quiz' }
  };
  var MAX_PDF_PAGES = 20;
  var OPTION_LETTERS = 'ABCD';

  var state = {
    loaded: false, loading: false, error: '', loadSeq: 0,
    notes: [], docs: [], docsLoaded: false,
    current: null, blankMode: false,
    options: { mode: 'detailed', style: 'student', paper: 'ruled', kind: 'notes' },
    draftSource: { tab: 'youtube', youtube: '', text: '', docId: '', focus: '' },
    busy: false, status: '', statusErr: false, jobId: '', jobCancelBusy: false, jobTimer: 0,
    uploadBusy: false, fileStatus: '', fileErr: false, fileInputKey: 0,
    dirty: false, saving: false, saveError: '', saveTimer: 0, savePromise: null, saveAgain: false,
    editVersion: 0, studyBusy: false, deleteConfirmId: null, deleteTimer: 0,
    cardStudy: { noteId: null, active: false, index: 0, flipped: false, order: [] },
    quizTry: { noteId: null, active: false, answers: {} }
  };

  function host() { return document.getElementById('pageNotes'); }
  function standaloneShell() {
    return !!(document.body && document.body.dataset && document.body.dataset.surface === 'notes');
  }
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
    try { if (typeof toast === 'function') { toast(msg); return; } } catch (e) {}
    try {
      var t = document.getElementById('toast');
      if (!t) {
        t = document.createElement('div');
        t.id = 'toast';
        t.setAttribute('role', 'status');
        t.setAttribute('aria-live', 'polite');
        document.body.appendChild(t);
      }
      t.textContent = String(msg == null ? '' : msg);
      t.classList.add('show');
      clearTimeout(toastMsg._timer);
      toastMsg._timer = setTimeout(function () { t.classList.remove('show'); }, 4200);
    } catch (e) {}
  }
  function apiError(data, fallback) {
    try { if (typeof apiErr === 'function') return apiErr({ data: data || {} }, fallback); } catch (e) {}
    return (data && data.error) ? String(data.error) : (fallback || 'Something went wrong.');
  }
  function noteTitle(note) {
    return String((note && note.content && note.content.title) || (note && note.title) || 'Untitled notes');
  }
  function styleInfo(id) { return STYLE_MAP[id] || STYLE_MAP.student; }
  function paperInfo(id) { return PAPER_MAP[id] || PAPER_MAP.ruled; }
  function optionLabel(list, id) {
    for (var i = 0; i < list.length; i++) if (list[i][0] === id) return list[i][1];
    return id;
  }
  function kindInfo(kind) { return KIND_INFO[kind] || KIND_INFO.notes; }
  function kindLabel(kind) { return kindInfo(kind).label; }
  function syncPracticeState(note) {
    var id = note && note.id != null ? note.id : null;
    if (state.cardStudy.noteId !== id) state.cardStudy = { noteId: id, active: false, index: 0, flipped: false, order: [] };
    if (state.quizTry.noteId !== id) state.quizTry = { noteId: id, active: false, answers: {} };
  }
  function safeText(value) { return String(value == null ? '' : value).replace(/\s+/g, ' ').trim(); }
  function stamp(date) {
    date = date || new Date();
    var p = function (n) { return String(n).padStart(2, '0'); };
    return date.getFullYear() + '-' + p(date.getMonth() + 1) + '-' + p(date.getDate()) + '-' + p(date.getHours()) + p(date.getMinutes());
  }
  function slugify(value) {
    return String(value || 'notes').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 42) || 'notes';
  }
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
  function syncOptionsFromNote(note) {
    state.options = {
      mode: note.mode || 'detailed',
      style: note.style || 'student',
      paper: note.paper || 'ruled',
      kind: note.kind || 'notes'
    };
  }
  function plainText(note) {
    if (!note || !note.content) return '';
    var c = note.content;
    var kind = note.kind || 'notes';
    var lines = [String(c.title || kindInfo(kind).label || 'Untitled notes')];
    if (c.subtitle) lines.push(String(c.subtitle));
    if (kind === 'flashcards') {
      (c.cards || []).forEach(function (card, idx) {
        if (!card) return;
        var front = safeText(card.front), back = safeText(card.back);
        if (!front && !back) return;
        lines.push('');
        lines.push(String(idx + 1) + '. ' + (card.type === 'cloze' ? 'Fill in the blank: ' : 'Q: ') + front);
        lines.push('   Answer: ' + back);
      });
    } else if (kind === 'quiz') {
      (c.questions || []).forEach(function (q, qi) {
        if (!q) return;
        var stem = safeText(q.question);
        var opts = Array.isArray(q.options) ? q.options : [];
        if (!stem && !opts.some(function (o) { return safeText(o); })) return;
        lines.push('');
        lines.push(String(qi + 1) + '. ' + stem);
        opts.slice(0, 4).forEach(function (opt, oi) {
          var clean = safeText(opt);
          if (clean) lines.push('   ' + OPTION_LETTERS.charAt(oi) + '. ' + clean);
        });
        var ans = Number(q.answer);
        if (isFinite(ans) && ans >= 0 && ans < 4) lines.push('   Answer: ' + OPTION_LETTERS.charAt(ans));
        var why = safeText(q.explanation);
        if (why) lines.push('   Why: ' + why);
      });
    } else {
      (c.sections || []).forEach(function (section) {
        var heading = safeText(section && section.heading);
        var points = Array.isArray(section && section.points) ? section.points : [];
        if (heading) { lines.push(''); lines.push(heading); }
        points.forEach(function (p) { var text = safeText(p); if (text) lines.push('- ' + text); });
      });
    }
    return lines.join('\n').trim();
  }

  /* ── Page loading and persistence ───────────────────────────────────── */
  function loadNotesPage() {
    if (state.loading) return;
    state.loading = true;
    state.error = '';
    if (!state.loaded) renderPage();
    var seq = ++state.loadSeq;
    Promise.all([
      fetch('/api/notes?limit=60', { cache: 'no-store' }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); }),
      fetch('/api/documents?limit=100', { cache: 'no-store' }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); }).catch(function () { return { ok: false, data: {} }; })
    ]).then(function (pair) {
      if (seq !== state.loadSeq) return;
      var notesRes = pair[0], docsRes = pair[1];
      if (!notesRes.ok || !notesRes.data || !notesRes.data.ok) throw new Error(apiError(notesRes.data, 'Could not load saved notes.'));
      state.notes = Array.isArray(notesRes.data.notes) ? notesRes.data.notes : [];
      if (docsRes && docsRes.ok && docsRes.data && docsRes.data.ok) {
        state.docs = (Array.isArray(docsRes.data.documents) ? docsRes.data.documents : []).map(function (d) {
          return { id: d.id, filename: d.filename || 'Document', chars: Number(d.chars) || 0, format: d.format || '' };
        });
        state.docsLoaded = true;
      }
      if (!state.current && !state.blankMode && state.notes.length > 0 && !state.dirty) {
        state.current = state.notes[0];
        syncOptionsFromNote(state.current);
        syncPracticeState(state.current);
      }
      if (state.current && !state.dirty && !state.saving) {
        var fresh = null;
        for (var i = 0; i < state.notes.length; i++) if (state.notes[i].id === state.current.id) { fresh = state.notes[i]; break; }
        if (fresh) { state.current = fresh; syncOptionsFromNote(fresh); syncPracticeState(fresh); }
      }
      state.loaded = true;
      state.loading = false;
    }).catch(function (e) {
      if (seq !== state.loadSeq) return;
      state.loading = false;
      state.error = (e && e.message) ? String(e.message) : 'Could not open Notes studio.';
    }).then(function () {
      if (seq !== state.loadSeq) return;
      if (document.body && document.body.dataset.page === 'notes') renderPage();
    });
  }

  function clampEditedText(target, text, max, label) {
    var clean = String(text == null ? '' : text).replace(/[\r\n]+/g, ' ');
    if (clean.length > max) {
      clean = clean.slice(0, max);
      if (target && target.textContent !== clean) target.textContent = clean;
      try {
        if (target && typeof document.createRange === 'function' && window.getSelection) {
          var range = document.createRange();
          range.selectNodeContents(target); range.collapse(false);
          var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
        }
      } catch (e) {}
      if (!state._limitNoticeAt || Date.now() - state._limitNoticeAt > 3500) {
        state._limitNoticeAt = Date.now();
        toastMsg((label || 'This field') + ' is limited to ' + max + ' characters.');
      }
    }
    return clean;
  }

  function updateSaveState() {
    var el = document.getElementById('nsSaveState');
    if (!el) return;
    el.classList.remove('is-saving', 'is-error');
    if (!state.current) {
      el.textContent = 'Ready';
      el.removeAttribute('role'); el.removeAttribute('tabindex'); el.removeAttribute('title');
      return;
    }
    if (state.saving) { el.textContent = 'Saving...'; el.classList.add('is-saving'); el.removeAttribute('role'); el.removeAttribute('tabindex'); return; }
    if (state.saveError) {
      el.textContent = 'Save failed - Retry';
      el.classList.add('is-error');
      el.setAttribute('role', 'button');
      el.setAttribute('tabindex', '0');
      el.title = state.saveError + '. Press to retry saving.';
      return;
    }
    el.removeAttribute('role'); el.removeAttribute('tabindex'); el.removeAttribute('title');
    if (state.dirty) { el.textContent = 'Unsaved changes'; return; }
    el.textContent = state.current.updated_at ? 'Saved ' + timeLabel(state.current.updated_at) : 'Saved';
  }

  function saveNoteKeepalive() {
    var note = state.current;
    if (!note || !note.id) return;
    if (!state.dirty && !state.saveTimer && !state.savePromise) return;
    if (state.saveTimer) { clearTimeout(state.saveTimer); state.saveTimer = 0; }
    var opts = Object.assign({}, state.options);
    var content = JSON.parse(JSON.stringify(note.content || { title: '', subtitle: '', sections: [] }));
    try {
      fetch('/api/notes/' + encodeURIComponent(String(note.id)), {
        method: 'PATCH', keepalive: true, credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: content, mode: opts.mode, style: opts.style, paper: opts.paper, kind: opts.kind })
      }).catch(function () {});
    } catch (e) {}
  }

  function bumpEdit() {
    state.editVersion++;
    state.dirty = true;
    state.saveError = '';
    updateSaveState();
    scheduleSave();
  }

  function scheduleSave(delay) {
    if (!state.current) return;
    if (state.saveTimer) clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(function () { state.saveTimer = 0; saveCurrentNote(); }, delay == null ? 650 : delay);
  }

  function saveCurrentNote() {
    if (state.saveTimer) { clearTimeout(state.saveTimer); state.saveTimer = 0; }
    if (!state.current) return Promise.resolve(false);
    if (state.savePromise) { state.saveAgain = true; return state.savePromise; }
    var note = state.current;
    if (!note.id) return Promise.resolve(false);
    var sentVersion = state.editVersion;
    var sentOptions = Object.assign({}, state.options);
    var sentContent = JSON.parse(JSON.stringify(note.content || { title: '', subtitle: '', sections: [] }));
    state.saving = true;
    state.saveError = '';
    updateSaveState();
    state.savePromise = fetch('/api/notes/' + encodeURIComponent(String(note.id)), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: sentContent, mode: sentOptions.mode, style: sentOptions.style, paper: sentOptions.paper, kind: sentOptions.kind })
    }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); }).then(function (res) {
      if (state.current !== note) return false;
      if (!res.ok || !res.data || !res.data.ok) {
        state.saveError = apiError(res.data, 'Could not save notes.');
        state.dirty = true;
        toastMsg('Could not save notes: ' + state.saveError);
        return false;
      }
      var saved = res.data.note || {};
      note.updated_at = saved.updated_at || note.updated_at;
      if (state.editVersion === sentVersion && saved.content) note.content = saved.content;
      var idx = -1;
      for (var i = 0; i < state.notes.length; i++) if (state.notes[i].id === note.id) { idx = i; break; }
      var item = Object.assign({}, note, saved, { content: state.editVersion === sentVersion ? (saved.content || note.content) : note.content });
      if (idx >= 0) state.notes[idx] = item; else state.notes.unshift(item);
      state.notes.sort(function (a, b) { return String(b.updated_at || '').localeCompare(String(a.updated_at || '')); });
      if (state.editVersion === sentVersion) state.dirty = false; else { state.dirty = true; state.saveAgain = true; }
      return true;
    }).catch(function (e) {
      if (state.current === note) state.saveError = (e && e.message) ? String(e.message) : 'Could not save notes.';
      state.dirty = true;
      toastMsg('Could not save notes. Check your connection and try again.');
      return false;
    }).then(function (val) {
      state.savePromise = null;
      state.saving = false;
      if (state.saveAgain) { state.saveAgain = false; scheduleSave(80); }
      updateSaveState();
      return val;
    });
    return state.savePromise;
  }

  function flushNoteSave() {
    if (!state.current) return Promise.resolve(true);
    var chain = state.savePromise ? state.savePromise : Promise.resolve();
    return chain.then(function () {
      if (!state.current) return true;
      if (state.dirty || state.saveTimer) return saveCurrentNote();
      return true;
    }).then(function () {
      if (state.savePromise) return state.savePromise;
      return true;
    });
  }

  function stopNoteJob() {
    if (state.jobTimer) { try { clearTimeout(state.jobTimer); } catch (e) {} }
    state.jobTimer = 0;
    state.jobId = '';
    state.jobCancelBusy = false;
  }
  function pollNotesJob(jobId) {
    return new Promise(function (resolve, reject) {
      var delay = 700;
      var stopped = false;
      function finish(ok, value) {
        if (stopped) return;
        stopped = true;
        if (state.jobTimer) { try { clearTimeout(state.jobTimer); } catch (e) {} }
        state.jobTimer = 0;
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
        state.jobTimer = setTimeout(tick, delay);
        delay = Math.min(5000, Math.round(delay * 1.5));
      }
      function tick() {
        state.jobTimer = 0;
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
              if (!result.note) { finish(false, new Error('Notes studio returned no note.')); return; }
              finish(true, { ok: true, note: result.note, seconds: result.seconds });
              return;
            }
            if (st === 'failed' || st === 'cancelled') {
              finish(false, new Error(job.error || (st === 'cancelled' ? 'Notes generation cancelled.' : 'Could not generate notes.')));
              return;
            }
            state.status = 'Structuring your notes' + (pct > 0 ? ' (' + pct + '%)' : '') + '...';
            try { var stEl = document.getElementById('nsStatus'); if (stEl) stEl.textContent = state.status; } catch (e) {}
            schedule();
          })
          .catch(function () { schedule(); });
      }
      schedule();
    });
  }
  function cancelNotesJob() {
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
    if (state.busy) return Promise.resolve(false);
    var tab = state.draftSource.tab;
    var payload = {
      source_kind: tab, mode: state.options.mode, style: state.options.style,
      paper: state.options.paper, kind: state.options.kind
    };
    var genKind = state.options.kind;
    var focusEl = document.getElementById('nsFocusInput');
    var focusText = String((focusEl && focusEl.value) || state.draftSource.focus || '').trim();
    if (focusEl) state.draftSource.focus = focusEl.value || '';
    if (focusText) payload.focus = focusText.slice(0, 300);
    if (tab === 'youtube') {
      var url = String(state.draftSource.youtube || '').trim();
      if (!url) { toastMsg('Paste a YouTube link first.'); var yt = document.getElementById('nsYoutubeUrl'); if (yt) yt.focus(); return Promise.resolve(false); }
      payload.url = url;
    } else if (tab === 'text') {
      var text = String(state.draftSource.text || '').trim();
      if (text.length < 20) { toastMsg('Paste a few sentences of study material first.'); var ta = document.getElementById('nsTextInput'); if (ta) ta.focus(); return Promise.resolve(false); }
      payload.text = text;
    } else {
      if (!state.draftSource.docId) { toastMsg('Choose a source document or upload a file first.'); return Promise.resolve(false); }
      payload.document_id = state.draftSource.docId;
    }
    state.busy = true;
    state.status = tab === 'youtube' ? ('Reading the video captions and shaping your ' + kindInfo(genKind).prompt + '...') : ('Structuring your ' + kindInfo(genKind).prompt + '...');
    state.statusErr = false;
    renderPage();
    return fetch('/api/notes/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.data) throw new Error(apiError(res.data, 'Could not generate notes.'));
        if (res.data.note) return res.data;
        var jid = res.data.job_id || res.data.id;
        if (res.status === 202 || jid) {
          state.jobId = String(jid || '');
          if (!state.jobId) throw new Error(apiError(res.data, 'Could not generate notes.'));
          renderPage();
          return pollNotesJob(state.jobId);
        }
        throw new Error(apiError(res.data, 'Could not generate notes.'));
      })
      .then(function (data) {
        var note = data.note;
        var doneKind = note.kind || genKind;
        state.busy = false;
        state.status = data.seconds ? (kindInfo(doneKind).label + ' ready in ' + String(data.seconds) + 's. Edit, restyle or download PNG or PDF.') : (kindInfo(doneKind).label + ' ready. Edit, restyle or download PNG or PDF.');
        state.statusErr = false;
        state.current = note;
        state.blankMode = false;
        state.dirty = false;
        state.saveError = '';
        syncOptionsFromNote(note);
        syncPracticeState(note);
        state.notes = [note].concat(state.notes.filter(function (n) { return n.id !== note.id; }));
        renderPage();
        toastMsg(kindInfo(doneKind).label + ' ready');
        return true;
      })
      .catch(function (e) {
        state.busy = false;
        state.status = (e && e.message) ? String(e.message) : 'Could not generate notes.';
        state.statusErr = !/cancelled/i.test(state.status);
        stopNoteJob();
        renderPage();
        return false;
      });
  }

  function newBlankSheet() {
    var proceed = state.dirty ? saveCurrentNote() : Promise.resolve(true);
    return proceed.then(function () {
      state.current = null;
      state.blankMode = true;
      state.dirty = false;
      state.saveError = '';
      state.status = '';
      state.statusErr = false;
      syncPracticeState(null);
      renderPage();
      var target = document.getElementById(state.draftSource.tab === 'text' ? 'nsTextInput' : (state.draftSource.tab === 'youtube' ? 'nsYoutubeUrl' : 'nsDocSelect'));
      if (target) { try { target.focus({ preventScroll: true }); } catch (e) {} }
    });
  }

  function openNoteById(id) {
    var proceed = state.dirty ? saveCurrentNote() : Promise.resolve(true);
    return proceed.then(function () {
      var found = null;
      for (var i = 0; i < state.notes.length; i++) if (state.notes[i].id === id) { found = state.notes[i]; break; }
      if (!found) return;
      state.current = Object.assign({}, found, { content: JSON.parse(JSON.stringify(found.content || { title: '', subtitle: '', sections: [] })) });
      state.blankMode = false;
      state.dirty = false;
      state.saveError = '';
      syncOptionsFromNote(state.current);
      syncPracticeState(state.current);
      state.editVersion++;
      renderPage();
      try { window.scrollTo({ top: 0, behavior: 'instant' }); } catch (e) { window.scrollTo(0, 0); }
    });
  }

  function deleteNoteById(note, btn) {
    if (!note) return;
    if (state.deleteConfirmId !== note.id) {
      state.deleteConfirmId = note.id;
      if (state.deleteTimer) clearTimeout(state.deleteTimer);
      if (btn) { btn.classList.add('is-danger'); btn.querySelector('span').textContent = 'Delete?'; }
      state.deleteTimer = setTimeout(function () {
        state.deleteConfirmId = null;
        var b = document.querySelector('.ns-note-card [data-ns-delete-note="' + String(note.id) + '"]');
        if (b) { b.classList.remove('is-danger'); var sp = b.querySelector('span'); if (sp) sp.textContent = 'Delete'; }
      }, 2800);
      return;
    }
    state.deleteConfirmId = null;
    fetch('/api/notes/' + encodeURIComponent(String(note.id)), { method: 'DELETE' })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not delete that sheet.'));
        state.notes = state.notes.filter(function (n) { return n.id !== note.id; });
        if (state.current && state.current.id === note.id) { state.current = null; state.blankMode = true; state.dirty = false; syncPracticeState(null); }
        renderPage();
        toastMsg('Notes sheet deleted');
      }).catch(function (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not delete that sheet.'); });
  }

  function uploadNoteFile(file) {
    if (!file || state.uploadBusy) return Promise.resolve(false);
    state.uploadBusy = true;
    state.fileErr = false;
    state.fileStatus = 'Reading ' + file.name + '...';
    renderPage();
    if (!window.ZivoEta || typeof window.ZivoEta.uploadFileAsync !== 'function') {
      state.uploadBusy = false;
      state.fileErr = true;
      state.fileStatus = 'Upload is unavailable right now. Paste the text instead.';
      renderPage();
      return Promise.resolve(false);
    }
    return window.ZivoEta.uploadFileAsync(file, { timeoutMs: 600000 })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Upload failed.'));
        if (!res.data.document_id) throw new Error('That upload finished without a saved source record.');
        var doc = { id: res.data.document_id, filename: res.data.filename || file.name, chars: Number(res.data.chars) || 0, format: res.data.format || '' };
        state.uploadBusy = false;
        state.fileErr = false;
        state.fileStatus = doc.filename + ' is ready for notes (' + doc.chars.toLocaleString() + ' characters extracted).';
        state.docs = [doc].concat(state.docs.filter(function (d) { return d.id !== doc.id; }));
        state.draftSource.tab = 'document';
        state.draftSource.docId = doc.id;
        renderPage();
        toastMsg('Source added');
        return true;
      }).catch(function (e) {
        state.uploadBusy = false;
        state.fileErr = true;
        state.fileStatus = (e && e.message) ? String(e.message) : 'Upload failed.';
        renderPage();
        return false;
      });
  }

  /* ── Editing helpers ────────────────────────────────────────────────── */
  function contentOf(note) {
    if (!note) return null;
    if (!note.content || typeof note.content !== 'object') note.content = {};
    var c = note.content;
    if (typeof c.title !== 'string') c.title = c.title == null ? '' : String(c.title);
    if (typeof c.subtitle !== 'string') c.subtitle = c.subtitle == null ? '' : String(c.subtitle);
    if (!Array.isArray(c.sections)) c.sections = [];
    if (!Array.isArray(c.cards)) c.cards = [];
    if (!Array.isArray(c.questions)) c.questions = [];
    return c;
  }
  function caretToEnd(node) {
    try {
      var range = document.createRange();
      range.selectNodeContents(node);
      range.collapse(false);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    } catch (e) {}
  }
  function addPoint(si, atIndex) {
    var content = contentOf(state.current);
    if (!content || !content.sections[si]) return;
    var points = content.sections[si].points;
    if (!Array.isArray(points)) points = content.sections[si].points = [];
    var index = (typeof atIndex === 'number' && atIndex >= 0 && atIndex <= points.length) ? atIndex : points.length;
    points.splice(index, 0, '');
    bumpEdit();
    renderPage();
    var selector = '.ns-section[data-ns-section="' + si + '"] .ns-point-row:nth-child(' + (index + 1) + ') .ns-point-text';
    var target = document.querySelector(selector);
    if (target) { try { target.focus({ preventScroll: true }); } catch (e) {} caretToEnd(target); }
  }
  function removePoint(si, pi) {
    var content = contentOf(state.current);
    if (!content || !content.sections[si]) return;
    var points = content.sections[si].points || [];
    points.splice(pi, 1);
    bumpEdit();
    renderPage();
  }
  function removeSection(si) {
    var content = contentOf(state.current);
    if (!content) return;
    content.sections.splice(si, 1);
    bumpEdit();
    renderPage();
  }
  function addSection() {
    var content = contentOf(state.current);
    if (!content) return;
    content.sections.push({ heading: 'New section', points: [''] });
    bumpEdit();
    renderPage();
    var rows = document.querySelectorAll('#nsPaper .ns-section');
    var last = rows[rows.length - 1];
    if (last) {
      var heading = last.querySelector('.ns-heading');
      if (heading) {
        try { heading.focus({ preventScroll: true }); } catch (e) {}
        var range = document.createRange(); range.selectNodeContents(heading); var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      }
      try { last.scrollIntoView({ block: 'nearest' }); } catch (e) {}
    }
  }

  /* ── Flashcard editing and flip-card study mode ────────────────────── */
  function addCard() {
    var content = contentOf(state.current);
    if (!content) return;
    content.cards.push({ front: '', back: '', type: 'qa' });
    state.cardStudy.active = false;
    state.cardStudy.order = [];
    state.cardStudy.flipped = false;
    bumpEdit();
    renderPage();
    var cards = document.querySelectorAll('#nsPaper .ns-card');
    var last = cards[cards.length - 1];
    if (last) {
      var front = last.querySelector('.ns-card-front');
      if (front) { try { front.focus({ preventScroll: true }); } catch (e) {} caretToEnd(front); }
      try { last.scrollIntoView({ block: 'nearest' }); } catch (e) {}
    }
  }
  function removeCard(idx) {
    var content = contentOf(state.current);
    if (!content || !content.cards[idx]) return;
    content.cards.splice(idx, 1);
    state.cardStudy.order = [];
    state.cardStudy.flipped = false;
    if (state.cardStudy.index >= content.cards.length) state.cardStudy.index = Math.max(0, content.cards.length - 1);
    if (!content.cards.length) state.cardStudy.active = false;
    bumpEdit();
    renderPage();
  }
  function toggleCardType(idx) {
    var content = contentOf(state.current);
    var card = content && content.cards[idx];
    if (!card) return;
    card.type = card.type === 'cloze' ? 'qa' : 'cloze';
    bumpEdit();
    renderPage();
  }
  function deckOrderFor() {
    var note = state.current;
    var cards = note ? (contentOf(note).cards || []) : [];
    var study = state.cardStudy;
    var order = Array.isArray(study.order) ? study.order : [];
    var valid = order.length === cards.length;
    if (valid) {
      for (var i = 0; i < order.length; i++) if (typeof order[i] !== 'number' || order[i] < 0 || order[i] >= cards.length) { valid = false; break; }
    }
    if (!valid) {
      order = [];
      for (var j = 0; j < cards.length; j++) order.push(j);
      study.order = order;
      if (study.index >= cards.length) study.index = 0;
    }
    if (!cards.length) { study.active = false; study.index = 0; study.flipped = false; }
    return order;
  }
  function toggleCardStudy() {
    if (!state.current) return;
    var cards = contentOf(state.current).cards || [];
    if (!cards.length) { toastMsg('Generate or add a flashcard first.'); return; }
    var study = state.cardStudy;
    study.active = !study.active;
    if (study.active) {
      study.order = [];
      study.index = 0;
      study.flipped = false;
      deckOrderFor();
    }
    renderPage();
  }
  function cardStudyStep(delta) {
    var order = deckOrderFor();
    if (!order.length) return;
    var study = state.cardStudy;
    study.index = (study.index + delta + order.length) % order.length;
    study.flipped = false;
    renderPage();
  }
  function flipCardStudy() {
    if (!state.cardStudy.active) return;
    state.cardStudy.flipped = !state.cardStudy.flipped;
    renderPage();
  }
  function shuffleCardStudy() {
    var order = deckOrderFor().slice();
    for (var i = order.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var tmp = order[i]; order[i] = order[j]; order[j] = tmp;
    }
    state.cardStudy.order = order;
    state.cardStudy.index = 0;
    state.cardStudy.flipped = false;
    renderPage();
  }
  function exitCardStudy() {
    state.cardStudy.active = false;
    state.cardStudy.flipped = false;
    renderPage();
  }

  /* ── Multiple-choice quiz editing and try mode ─────────────────────── */
  function addQuestion() {
    var content = contentOf(state.current);
    if (!content) return;
    content.questions.push({ question: '', options: ['', '', '', ''], answer: 0, explanation: '' });
    state.quizTry.active = false;
    state.quizTry.answers = {};
    bumpEdit();
    renderPage();
    var rows = document.querySelectorAll('#nsPaper .ns-question');
    var last = rows[rows.length - 1];
    if (last) {
      var stem = last.querySelector('.ns-question-text');
      if (stem) { try { stem.focus({ preventScroll: true }); } catch (e) {} caretToEnd(stem); }
      try { last.scrollIntoView({ block: 'nearest' }); } catch (e) {}
    }
  }
  function removeQuestion(idx) {
    var content = contentOf(state.current);
    if (!content || !content.questions[idx]) return;
    content.questions.splice(idx, 1);
    state.quizTry.answers = {};
    if (!content.questions.length) state.quizTry.active = false;
    bumpEdit();
    renderPage();
  }
  function setCorrectOption(qi, oi) {
    var content = contentOf(state.current);
    var q = content && content.questions[qi];
    if (!q) return;
    q.answer = oi;
    bumpEdit();
    renderPage();
  }
  function toggleQuizTry() {
    if (!state.current) return;
    var questions = contentOf(state.current).questions || [];
    if (!questions.length) { toastMsg('Generate or add a quiz question first.'); return; }
    state.quizTry.active = !state.quizTry.active;
    state.quizTry.answers = {};
    renderPage();
  }
  function resetQuizTry() {
    state.quizTry.answers = {};
    renderPage();
  }
  function exitQuizTry() {
    state.quizTry.active = false;
    state.quizTry.answers = {};
    renderPage();
  }
  function answerQuizQuestion(qi, oi) {
    if (!state.quizTry.active) return;
    if (state.quizTry.answers[qi] != null) return;
    state.quizTry.answers[qi] = oi;
    renderPage();
  }
  function quizScore() {
    var questions = state.current ? (contentOf(state.current).questions || []) : [];
    var corr = 0, answered = 0;
    questions.forEach(function (q, qi) {
      var choice = state.quizTry.answers[qi];
      if (choice == null) return;
      answered++;
      if (Number(q.answer) === Number(choice)) corr++;
    });
    return { correct: corr, answered: answered, total: questions.length };
  }

  function setOption(key, value) {
    if (state.current) {
      var cur = state.current;
      if (key === 'style') { cur.style = value; state.options.style = value; }
      else if (key === 'paper') { cur.paper = value; state.options.paper = value; }
      else if (key === 'mode') { cur.mode = value; state.options.mode = value; }
      else if (key === 'kind') {
        cur.kind = value; state.options.kind = value;
        contentOf(cur);
        state.cardStudy = { noteId: cur.id, active: false, index: 0, flipped: false, order: [] };
        state.quizTry = { noteId: cur.id, active: false, answers: {} };
      }
      bumpEdit();
      renderPage();
    } else {
      state.options[key] = value;
      renderPage();
    }
  }

  /* ── Rendering ──────────────────────────────────────────────────────── */
  function renderPage() {
    var page = host();
    if (!page || !document.body || document.body.dataset.page !== 'notes') return;
    var active = document.activeElement;
    var preserveId = (active && page.contains(active) && active.id) ? active.id : '';
    page.textContent = '';
    if (!state.loaded && state.loading) {
      page.appendChild(elm('header', 'page-head'));
      var hd0 = page.querySelector('.page-head');
      hd0.appendChild(elm('div', 'page-head-main'));
      var m0 = hd0.querySelector('.page-head-main');
      m0.appendChild(elm('h1', 'page-title', 'Notes studio'));
      m0.appendChild(elm('p', 'page-sub', 'Turn a YouTube lecture, PDF, shelf source or pasted text into editable handwritten notes, revision sheets, flashcards or quizzes.'));
      var loadBox = elm('div', 'ns-panel ns-loading-box', 'Opening Notes studio...');
      loadBox.setAttribute('role', 'status');
      page.appendChild(loadBox);
      return;
    }
    if (!state.loaded && state.error) {
      page.appendChild(elm('header', 'page-head'));
      var hdErr = page.querySelector('.page-head');
      hdErr.appendChild(elm('div', 'page-head-main'));
      hdErr.querySelector('.page-head-main').appendChild(elm('h1', 'page-title', 'Notes studio'));
      var errBox = elm('div', 'ns-panel');
      errBox.appendChild(elm('p', 'ns-status is-error', state.error));
      errBox.appendChild(mkBtn('Try again', 'pg-btn is-primary', function () { state.error = ''; loadNotesPage(); }));
      page.appendChild(errBox);
      return;
    }

    // Page header with existing pageHeader helper when available.
    if (typeof pageHeader === 'function') {
      var headerActions = [
        { label: 'New sheet', cls: 'pg-btn', id: 'nsNewSheetBtn', onClick: newBlankSheet },
        { label: 'Refresh', cls: 'pg-btn', id: 'nsRefreshBtn', onClick: function () { state.error = ''; loadNotesPage(); } }
      ];
      if (!standaloneShell()) {
        headerActions.push({ label: 'Open standalone', cls: 'pg-btn', id: 'nsStandaloneBtn', onClick: function () { window.location.href = '/notes/'; } });
      }
      page.appendChild(pageHeader('notes', 'Notes studio', 'Notes studio', 'Turn a YouTube lecture, PDF, shelf source or pasted text into handwritten notes, revision sheets, flashcards or quizzes, then edit, study and export.', headerActions));
    } else {
      var head = elm('header', 'page-head');
      var main = elm('div', 'page-head-main');
      main.appendChild(elm('h1', 'page-title', 'Notes studio'));
      main.appendChild(elm('p', 'page-sub', 'Turn a YouTube lecture, PDF, shelf source or pasted text into editable handwritten notes, revision sheets, flashcards or quizzes.'));
      head.appendChild(main);
      page.appendChild(head);
    }

    var studio = elm('div', 'ns-studio');
    studio.appendChild(buildSettingsPanel());
    var previewCol = elm('div', 'ns-preview-col');
    previewCol.appendChild(buildPreviewCard());
    studio.appendChild(previewCol);
    page.appendChild(studio);
    page.appendChild(buildSavedSection());
    var again = preserveId ? document.getElementById(preserveId) : null;
    if (again) { try { again.focus({ preventScroll: true }); } catch (e) {} }
  }

  function buildSettingsPanel() {
    var panel = elm('aside', 'ns-panel ns-settings');
    panel.appendChild(elm('span', 'ns-kicker', 'Create'));
    panel.appendChild(elm('h2', '', 'Turn a source into study material'));
    panel.appendChild(elm('p', 'ns-panel-sub', 'Pick a YouTube link, your own text or a shelf document. Zivo shapes it into notes, a revision sheet, flashcards or a quiz, then you style and edit the page.'));

    var tabs = elm('div', 'ns-tabs');
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', 'Notes source');
    [['youtube', 'YouTube'], ['text', 'Paste text'], ['document', 'PDF / shelf']].forEach(function (tab) {
      var on = state.draftSource.tab === tab[0];
      var b = elm('button', 'ns-tab' + (on ? ' is-active' : ''), tab[1]);
      b.type = 'button';
      b.dataset.nsSourceTab = tab[0];
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.addEventListener('click', function () {
        state.draftSource.tab = tab[0];
        renderPage();
        var focusMap = { youtube: 'nsYoutubeUrl', text: 'nsTextInput', document: 'nsDocSelect' };
        var f = document.getElementById(focusMap[tab[0]]);
        if (f) { try { f.focus({ preventScroll: true }); } catch (e) {} }
      });
      tabs.appendChild(b);
    });
    panel.appendChild(tabs);

    if (state.draftSource.tab === 'youtube') {
      var ytField = elm('div', 'ns-field');
      ytField.appendChild(elm('label', '', 'YouTube lecture link'));
      var ytInput = document.createElement('input');
      ytInput.type = 'url'; ytInput.id = 'nsYoutubeUrl'; ytInput.className = 'ns-input';
      ytInput.placeholder = 'https://www.youtube.com/watch?v=...';
      ytInput.value = state.draftSource.youtube || '';
      ytInput.autocomplete = 'off'; ytInput.spellcheck = false;
      ytInput.addEventListener('input', function () { state.draftSource.youtube = ytInput.value; });
      ytInput.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); if (!state.busy) generateNow(); } });
      ytField.appendChild(ytInput);
      ytField.appendChild(elm('p', 'ns-hint', 'Uses the video captions or auto-generated subtitles. Zivo never downloads the video or audio.'));
      panel.appendChild(ytField);
    } else if (state.draftSource.tab === 'text') {
      var txtField = elm('div', 'ns-field');
      txtField.appendChild(elm('label', '', 'Study material'));
      var ta = document.createElement('textarea');
      ta.id = 'nsTextInput'; ta.className = 'ns-textarea'; ta.rows = 6;
      ta.placeholder = 'Paste lecture notes, an article, a transcript or any text you want to learn.';
      ta.value = state.draftSource.text || '';
      ta.spellcheck = false;
      var countEl = elm('p', 'ns-hint', (String(state.draftSource.text || '').length).toLocaleString() + ' characters');
      ta.addEventListener('input', function () {
        state.draftSource.text = ta.value;
        countEl.textContent = ta.value.length.toLocaleString() + ' characters';
      });
      txtField.appendChild(ta);
      txtField.appendChild(countEl);
      panel.appendChild(txtField);
    } else {
      var docField = elm('div', 'ns-field');
      docField.appendChild(elm('label', '', 'Source shelf document'));
      var sel = document.createElement('select');
      sel.id = 'nsDocSelect'; sel.className = 'ns-select';
      var opt0 = document.createElement('option'); opt0.value = ''; opt0.textContent = state.docs.length ? 'Choose a document...' : 'No documents on your shelf yet';
      sel.appendChild(opt0);
      state.docs.forEach(function (d) {
        var o = document.createElement('option');
        o.value = d.id;
        o.textContent = (d.filename || 'Document') + ' (' + Number(d.chars || 0).toLocaleString() + ' chars)';
        if (state.draftSource.docId === d.id) o.selected = true;
        sel.appendChild(o);
      });
      sel.addEventListener('change', function () { state.draftSource.docId = sel.value; });
      docField.appendChild(sel);
      var row = elm('div', 'ns-upload-row');
      var fileInput = document.createElement('input');
      fileInput.type = 'file'; fileInput.id = 'nsFileInput'; fileInput.hidden = true; fileInput.tabIndex = -1;
      fileInput.accept = '.pdf,.docx,.pptx,.xlsx,.epub,.txt,.md,.csv,.tsv,.json,.html,.htm,image/*';
      fileInput.addEventListener('change', function () {
        var f = fileInput.files && fileInput.files[0];
        if (f) uploadNoteFile(f).then(function () { try { fileInput.value = ''; } catch (e) {} });
      });
      var uploadBtn = mkBtn(state.uploadBusy ? 'Reading file...' : 'Upload PDF or file', 'pg-btn is-sm', function () {
        if (state.uploadBusy) return;
        fileInput.value = ''; fileInput.click();
      }, { id: 'nsUploadBtn', disabled: state.uploadBusy });
      row.append(uploadBtn, fileInput);
      docField.appendChild(row);
      if (state.fileStatus) {
        var fs = elm('p', 'ns-file-status' + (state.fileErr ? ' is-error' : ''), state.fileStatus);
        fs.id = 'nsFileStatus'; fs.setAttribute('role', 'status');
        docField.appendChild(fs);
      }
      docField.appendChild(elm('p', 'ns-hint', 'PDF, Word, PowerPoint, Excel, EPUB, text, Markdown, CSV or images. Uploaded files also stay in Sources.'));
      panel.appendChild(docField);
    }

    var focusField = elm('div', 'ns-field');
    focusField.appendChild(elm('label', '', 'Focus (optional)'));
    var focusInput = document.createElement('input');
    focusInput.type = 'text'; focusInput.id = 'nsFocusInput'; focusInput.className = 'ns-input';
    focusInput.maxLength = 300; focusInput.placeholder = 'e.g. exam formulas, key causes and effects';
    focusInput.value = state.draftSource.focus || '';
    focusInput.autocomplete = 'off'; focusInput.spellcheck = false;
    focusInput.setAttribute('aria-label', 'Optional focus for the notes');
    focusInput.addEventListener('input', function () { state.draftSource.focus = focusInput.value; });
    focusInput.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); if (!state.busy) generateNow(); } });
    focusField.appendChild(focusInput);
    focusField.appendChild(elm('p', 'ns-hint', 'Optional. Narrows long sources to the passages most relevant to your focus.'));
    panel.appendChild(focusField);

    // Output kind
    var outGroup = elm('div', 'ns-group');
    var outHead = elm('div', 'ns-group-head');
    outHead.appendChild(elm('span', 'ns-group-title', 'Output'));
    outHead.appendChild(elm('span', 'ns-group-note', '4 study formats'));
    outGroup.appendChild(outHead);
    var seg = elm('div', 'ns-segment');
    seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Output kind');
    KINDS.forEach(function (k) {
      var on = state.options.kind === k[0];
      var b = elm('button', 'ns-seg-btn' + (on ? ' is-active' : ''), k[1]);
      b.type = 'button'; b.dataset.nsKind = k[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.title = k[2];
      b.addEventListener('click', function () { if (state.options.kind !== k[0]) setOption('kind', k[0]); });
      seg.appendChild(b);
    });
    outGroup.appendChild(seg);
    panel.appendChild(outGroup);

    // Mode
    var modeGroup = elm('div', 'ns-group');
    var modeHead = elm('div', 'ns-group-head');
    modeHead.appendChild(elm('span', 'ns-group-title', 'Study mode'));
    modeHead.appendChild(elm('span', 'ns-group-note', 'Density and depth'));
    modeGroup.appendChild(modeHead);
    var modes = elm('div', 'ns-mode-grid');
    modes.setAttribute('role', 'group'); modes.setAttribute('aria-label', 'Study mode');
    MODES.forEach(function (m) {
      var on = state.options.mode === m[0];
      var b = elm('button', 'ns-mode' + (on ? ' is-active' : ''));
      b.type = 'button'; b.dataset.nsMode = m[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.appendChild(elm('b', '', m[1]));
      b.appendChild(elm('small', '', m[2]));
      b.addEventListener('click', function () { if (state.options.mode !== m[0]) setOption('mode', m[0]); });
      modes.appendChild(b);
    });
    modeGroup.appendChild(modes);
    // Keep modeGroup/styleGroup/paperGroup inside discBody instead of appending directly.

    // Handwriting style
    var styleGroup = elm('div', 'ns-group');
    var styleHead = elm('div', 'ns-group-head');
    styleHead.appendChild(elm('span', 'ns-group-title', 'Handwriting style'));
    styleHead.appendChild(elm('span', 'ns-group-note', STYLES.length + ' styles'));
    styleGroup.appendChild(styleHead);
    var sgrid = elm('div', 'ns-style-grid');
    sgrid.setAttribute('role', 'group'); sgrid.setAttribute('aria-label', 'Handwriting style');
    STYLES.forEach(function (s) {
      var on = state.options.style === s[0];
      var b = elm('button', 'ns-style-opt ns-style-' + s[0] + (on ? ' is-active' : ''));
      b.type = 'button'; b.dataset.nsStyle = s[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.setAttribute('aria-label', s[1] + ' handwriting style');
      var aa = elm('span', 'ns-style-aa', 'Aa');
      aa.style.fontFamily = s[2];
      b.appendChild(aa);
      b.appendChild(elm('span', 'ns-style-name', s[1]));
      b.addEventListener('click', function () { if (state.options.style !== s[0]) setOption('style', s[0]); });
      sgrid.appendChild(b);
    });
    styleGroup.appendChild(sgrid);


    // Paper layout
    var paperGroup = elm('div', 'ns-group');
    var paperHead = elm('div', 'ns-group-head');
    paperHead.appendChild(elm('span', 'ns-group-title', 'Paper layout'));
    paperHead.appendChild(elm('span', 'ns-group-note', PAPERS.length + ' layouts'));
    paperGroup.appendChild(paperHead);
    var pgrid = elm('div', 'ns-paper-grid');
    pgrid.setAttribute('role', 'group'); pgrid.setAttribute('aria-label', 'Paper layout');
    PAPERS.forEach(function (p) {
      var on = state.options.paper === p[0];
      var b = elm('button', 'ns-paper-opt' + (on ? ' is-active' : ''));
      b.type = 'button'; b.dataset.nsPaper = p[0];
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.setAttribute('aria-label', p[1] + ' paper layout');
      b.appendChild(elm('span', 'ns-swatch sw-' + p[0]));
      b.appendChild(elm('span', 'ns-paper-name', p[1]));
      b.addEventListener('click', function () { if (state.options.paper !== p[0]) setOption('paper', p[0]); });
      pgrid.appendChild(b);
    });
    paperGroup.appendChild(pgrid);

    // Collapsible secondary customization keeps Source -> Generate front and center.
    var disc = document.createElement('details');
    disc.className = 'zs-disclosure';
    if (state.customizeOpen) disc.open = true;
    disc.addEventListener('toggle', function () { state.customizeOpen = !!disc.open; });
    var discSum = document.createElement('summary');
    discSum.appendChild(elm('span', '', 'Customize'));
    var curModeLabel = (MODES.filter(function (m) { return m[0] === state.options.mode; })[0] || ['', 'Detailed'])[1];
    var curStyleLabel = (STYLES.filter(function (s) { return s[0] === state.options.style; })[0] || ['', 'Classic'])[1];
    var curPaperLabel = (PAPERS.filter(function (p) { return p[0] === state.options.paper; })[0] || ['', 'Ruled'])[1];
    discSum.appendChild(elm('span', 'zs-disc-meta', curModeLabel + ' · ' + curStyleLabel + ' · ' + curPaperLabel));
    disc.appendChild(discSum);
    var discBody = elm('div', 'zs-disclosure-body');
    discBody.appendChild(modeGroup);
    discBody.appendChild(styleGroup);
    discBody.appendChild(paperGroup);
    disc.appendChild(discBody);
    panel.appendChild(disc);


    // Generate row
    var genRow = elm('div', 'ns-gen-row');
    var genLabel = state.busy ? 'Generating...' : ({
      notes: 'Generate notes', revision: 'Generate revision sheet',
      flashcards: 'Generate flashcards', quiz: 'Generate quiz'
    }[state.options.kind] || 'Generate notes');
    var genBtn = mkBtn(genLabel, 'pg-btn is-primary ns-gen-btn', function () { if (!state.busy) generateNow(); }, { id: 'nsGenerateBtn', disabled: state.busy });
    genRow.appendChild(genBtn);
    if (state.jobId) {
      genRow.appendChild(mkBtn(state.jobCancelBusy ? 'Cancelling...' : 'Cancel', 'pg-btn is-sm', cancelNotesJob, { id: 'nsCancelJobBtn', disabled: state.jobCancelBusy, title: 'Cancel this generation job' }));
    }
    panel.appendChild(genRow);
    var status = elm('p', 'ns-status' + (state.statusErr ? ' is-error' : ''), state.status || '');
    status.id = 'nsStatus'; status.setAttribute('role', 'status');
    panel.appendChild(status);
    return panel;
  }

  function buildPreviewCard() {
    var card = elm('section', 'ns-preview-card');
    var has = !!state.current;
    var activeKind = has ? (state.current.kind || state.options.kind) : state.options.kind;
    if (!KIND_INFO[activeKind]) activeKind = 'notes';
    var head = elm('div', 'ns-preview-head');
    var txtWrap = elm('div', '');
    txtWrap.appendChild(elm('span', 'ns-kicker', 'Live preview'));
    var title = has ? noteTitle(state.current) : 'No sheet open';
    var titleEl = elm('p', 'ns-preview-title', title);
    titleEl.id = 'nsPreviewTitle';
    txtWrap.appendChild(titleEl);
    head.appendChild(txtWrap);
    var saveEl = elm('span', 'ns-save-state', 'Ready');
    saveEl.id = 'nsSaveState';
    saveEl.setAttribute('aria-live', 'polite');
    saveEl.addEventListener('click', function () { if (state.current && state.saveError) { state.saveError = ''; state.dirty = true; saveCurrentNote(); } });
    saveEl.addEventListener('keydown', function (e) {
      if ((e.key === 'Enter' || e.key === ' ') && state.current && state.saveError) { e.preventDefault(); state.saveError = ''; state.dirty = true; saveCurrentNote(); }
    });
    head.appendChild(saveEl);
    card.appendChild(head);

    var toolbar = elm('div', 'ns-toolbar');
    var standalone = standaloneShell();
    if (!has) toolbar.classList.add('is-empty');
    toolbar.appendChild(mkBtn('Copy', 'pg-btn is-sm', copyCurrentNote, { id: 'nsCopyBtn', disabled: !has || state.busy }));
    toolbar.appendChild(mkBtn('PNG', 'pg-btn is-sm', function () { exportPng(); }, { id: 'nsPngBtn', disabled: !has || state.busy, title: 'Download this sheet as a high-quality PNG image' }));
    toolbar.appendChild(mkBtn(standalone ? 'Download PDF' : 'PDF', standalone ? 'pg-btn is-sm is-primary ns-pdf-btn' : 'pg-btn is-sm', function () { exportPdf(); }, { id: 'nsPdfBtn', disabled: !has || state.busy, title: 'Download this sheet as a PDF' }));
    toolbar.appendChild(elm('span', 'ns-toolbar-spacer'));
    if (activeKind === 'flashcards') {
      toolbar.appendChild(mkBtn(state.cardStudy.active ? 'Edit cards' : 'Study cards', 'pg-btn is-sm ns-kind-action', toggleCardStudy, {
        id: 'nsStudyToggleBtn', disabled: !has || state.busy, title: state.cardStudy.active ? 'Back to card editing' : 'Flip through your flashcards in study mode'
      }));
      if (!state.cardStudy.active) {
        toolbar.appendChild(mkBtn('Add card', 'pg-btn is-sm', addCard, { id: 'nsAddCardBtn', disabled: !has || state.busy, title: 'Add a flashcard to the deck' }));
      }
      if (!standalone) toolbar.appendChild(mkBtn('Ask Zivo', 'pg-btn is-sm', function () { handoffToTutor('quiz'); }, { id: 'nsQuizBtn', disabled: !has || state.busy || state.studyBusy, title: 'Ask Zivo to check your understanding of this deck' }));
      toolbar.appendChild(mkBtn('Send to Review', 'pg-btn is-sm', function () { sendNoteToReview(); }, { id: 'nsToReviewBtn', disabled: !has || state.busy || state.studyBusy, title: 'Add this flashcard deck to your spaced review queue' }));
    } else if (activeKind === 'quiz') {
      toolbar.appendChild(mkBtn(state.quizTry.active ? 'Edit quiz' : 'Try quiz', 'pg-btn is-sm ns-kind-action', toggleQuizTry, {
        id: 'nsTryQuizBtn', disabled: !has || state.busy, title: state.quizTry.active ? 'Back to question editing' : 'Answer the quiz and see instant feedback'
      }));
      if (!state.quizTry.active) {
        toolbar.appendChild(mkBtn('Add question', 'pg-btn is-sm', addQuestion, { id: 'nsAddQuestionBtn', disabled: !has || state.busy, title: 'Add a multiple-choice question' }));
      }
      if (!standalone) toolbar.appendChild(mkBtn('Ask Zivo', 'pg-btn is-sm', function () { handoffToTutor('quiz'); }, { id: 'nsQuizBtn', disabled: !has || state.busy || state.studyBusy, title: 'Ask Zivo about this quiz' }));
      toolbar.appendChild(mkBtn('Send to Review', 'pg-btn is-sm', function () { sendNoteToReview(); }, { id: 'nsToReviewBtn', disabled: !has || state.busy || state.studyBusy, title: 'Add these quiz questions to your spaced review queue' }));
    } else {
      toolbar.appendChild(mkBtn('Add section', 'pg-btn is-sm', addSection, { id: 'nsAddSectionBtn', disabled: !has || state.busy, title: 'Add a new section to the sheet' }));
      if (!standalone) {
        toolbar.appendChild(mkBtn('Quiz me', 'pg-btn is-sm', function () { handoffToTutor('quiz'); }, { id: 'nsQuizBtn', disabled: !has || state.busy || state.studyBusy, title: 'Ask Zivo to quiz you on this sheet' }));
        toolbar.appendChild(mkBtn('Flashcards', 'pg-btn is-sm', function () { handoffToTutor('flashcards'); }, { id: 'nsFlashcardsBtn', disabled: !has || state.busy || state.studyBusy, title: 'Ask Zivo to make flashcards from this sheet' }));
      }
    }
    card.appendChild(toolbar);

    var stage = elm('div', 'ns-stage');
    stage.id = 'nsStage';
    if (has) stage.appendChild(buildPaperEl(state.current));
    else {
      var empty = elm('div', 'ns-empty-paper');
      var artFrame = elm('div', 'zivo-empty-art-frame');
      artFrame.setAttribute('aria-hidden', 'true');
      var artImg = document.createElement('img');
      artImg.src = '/site/assets/tools/notes.svg';
      artImg.alt = '';
      artImg.decoding = 'async';
      artFrame.appendChild(artImg);
      empty.appendChild(artFrame);
      var info = kindInfo(activeKind);
      empty.appendChild(elm('b', '', 'Your ' + info.label.toLowerCase() + ' will appear here'));
      var emptyCopy = {
        notes: 'Add a link, a file or some text on the left, then press Generate notes. You can edit everything on the paper.',
        revision: 'Add a link, a file or some text on the left, then press Generate revision sheet.',
        flashcards: 'Add a link, a file or some text on the left, then press Generate flashcards.',
        quiz: 'Add a link, a file or some text on the left, then press Generate quiz.'
      }[activeKind];
      empty.appendChild(elm('p', '', emptyCopy));
      var lines = elm('div', 'ns-empty-lines');
      for (var i = 0; i < 4; i++) lines.appendChild(elm('i', ''));
      empty.appendChild(lines);
      var sampleBtn = elm('button', 'zs-sample-btn', 'Try a sample');
      sampleBtn.type = 'button';
      sampleBtn.addEventListener('click', function () {
        state.draftSource.tab = 'text';
        state.draftSource.text = 'Photosynthesis converts light energy into chemical energy inside chloroplasts. Light-dependent reactions split water to release oxygen and produce ATP and NADPH. The Calvin cycle then uses that energy to fix carbon dioxide into glucose.';
        state.draftSource.focus = 'Key stages, inputs and outputs';
        state.status = 'Sample passage loaded. Press Generate notes to try it.';
        state.statusErr = false;
        renderPage();
      });
      empty.appendChild(sampleBtn);
      stage.appendChild(empty);
    }
    card.appendChild(stage);

    var foot = elm('div', 'ns-preview-foot');
    if (has) {
      var n = state.current;
      var nKind = n.kind || 'notes';
      foot.appendChild(elm('span', 'ns-chip', kindLabel(nKind)));
      foot.appendChild(elm('span', 'ns-chip', optionLabel(MODES, n.mode || 'detailed')));
      if (nKind === 'flashcards') {
        var cardCount = (contentOf(n).cards || []).length;
        foot.appendChild(elm('span', 'ns-chip', cardCount + (cardCount === 1 ? ' card' : ' cards')));
      } else if (nKind === 'quiz') {
        var qCount = (contentOf(n).questions || []).length;
        foot.appendChild(elm('span', 'ns-chip', qCount + (qCount === 1 ? ' question' : ' questions')));
      }
      foot.appendChild(elm('span', 'ns-chip', optionLabel(STYLES.map(function (s) { return [s[0], s[1]]; }), n.style || 'student') + ' hand'));
      foot.appendChild(elm('span', 'ns-chip', optionLabel(PAPERS, n.paper || 'ruled')));
      if (n.source_label) foot.appendChild(elm('span', 'ns-chip', 'Source: ' + String(n.source_label).slice(0, 48)));
      if (n.updated_at) foot.appendChild(elm('span', '', 'Updated ' + timeLabel(n.updated_at)));
    } else {
      foot.appendChild(elm('span', 'ns-chip', 'YouTube'));
      foot.appendChild(elm('span', 'ns-chip', 'PDF / shelf'));
      foot.appendChild(elm('span', 'ns-chip', 'Paste text'));
      foot.appendChild(elm('span', '', 'Free, editable and saved in your workspace.'));
    }
    card.appendChild(foot);
    if (state.current) updateSaveState();
    return card;
  }

  function paperActionBtn(label, cls, dataset, ariaLabel, title) {
    var b = elm('button', cls || 'ns-paper-btn', label);
    b.type = 'button';
    if (dataset) Object.keys(dataset).forEach(function (k) { b.dataset[k] = String(dataset[k]); });
    if (ariaLabel) b.setAttribute('aria-label', ariaLabel);
    if (title) b.title = title;
    return b;
  }

  function buildNotesBody(body, content) {
    var sections = Array.isArray(content.sections) ? content.sections : [];
    if (!sections.length) {
      var emptySec = elm('section', 'ns-section');
      emptySec.dataset.nsSection = '0';
      var h = elm('div', 'ns-section-head');
      h.appendChild(elm('span', 'ns-section-num', '01'));
      var hed = elm('span', 'ns-heading', '');
      hed.contentEditable = 'true'; hed.spellcheck = false;
      hed.dataset.nsField = 'heading'; hed.dataset.nsSection = '0'; hed.dataset.nsPlaceholder = 'Section heading';
      h.appendChild(hed);
      emptySec.appendChild(h);
      var ul0 = elm('ul', 'ns-points');
      emptySec.appendChild(ul0);
      var add0 = elm('button', 'ns-add-point', '+ Add point');
      add0.type = 'button'; add0.dataset.nsAddPoint = '0';
      add0.setAttribute('aria-label', 'Add point to section 1');
      emptySec.appendChild(add0);
      body.appendChild(emptySec);
      return;
    }
    sections.forEach(function (section, si) {
      var sec = elm('section', 'ns-section');
      sec.dataset.nsSection = String(si);
      var sh = elm('div', 'ns-section-head');
      sh.appendChild(elm('span', 'ns-section-num', String(si + 1).padStart(2, '0')));
      var heading = elm('span', 'ns-heading', (section && section.heading) || '');
      heading.contentEditable = 'true'; heading.spellcheck = false;
      heading.dataset.nsField = 'heading'; heading.dataset.nsSection = String(si);
      heading.dataset.nsPlaceholder = 'Section heading';
      heading.setAttribute('role', 'textbox'); heading.setAttribute('aria-label', 'Section ' + (si + 1) + ' heading');
      sh.appendChild(heading);
      var rm = elm('button', 'ns-edit-btn', '×');
      rm.type = 'button'; rm.dataset.nsRemoveSection = String(si);
      rm.setAttribute('aria-label', 'Remove section ' + (si + 1)); rm.title = 'Remove section';
      sh.appendChild(rm);
      sec.appendChild(sh);
      var ul = elm('ul', 'ns-points');
      var points = (section && Array.isArray(section.points)) ? section.points : [];
      points.forEach(function (point, pi) {
        var li = elm('li', 'ns-point-row');
        var bullet = elm('span', 'ns-bullet', '•'); bullet.setAttribute('aria-hidden', 'true');
        li.appendChild(bullet);
        var txt = elm('span', 'ns-point-text', point || '');
        txt.contentEditable = 'true'; txt.spellcheck = false;
        txt.dataset.nsField = 'point'; txt.dataset.nsSection = String(si); txt.dataset.nsPoint = String(pi);
        txt.dataset.nsPlaceholder = 'Write a study point';
        txt.setAttribute('role', 'textbox'); txt.setAttribute('aria-label', 'Section ' + (si + 1) + ', point ' + (pi + 1));
        li.appendChild(txt);
        var rmp = elm('button', 'ns-edit-btn', '×');
        rmp.type = 'button'; rmp.dataset.nsRemovePoint = String(pi); rmp.dataset.nsSection = String(si);
        rmp.setAttribute('aria-label', 'Remove point ' + (pi + 1)); rmp.title = 'Remove point';
        li.appendChild(rmp);
        ul.appendChild(li);
      });
      sec.appendChild(ul);
      var add = elm('button', 'ns-add-point', '+ Add point');
      add.type = 'button'; add.dataset.nsAddPoint = String(si);
      add.setAttribute('aria-label', 'Add point to section ' + (si + 1));
      sec.appendChild(add);
      body.appendChild(sec);
    });
  }

  function buildFlashcardBody(body, content) {
    var cards = Array.isArray(content.cards) ? content.cards : [];
    if (state.cardStudy.active) {
      if (!cards.length) {
        state.cardStudy.active = false;
        buildFlashcardBody(body, content);
        return;
      }
      var order = deckOrderFor();
      if (state.cardStudy.index < 0 || state.cardStudy.index >= order.length) state.cardStudy.index = 0;
      var actual = order[state.cardStudy.index];
      var card = cards[actual] || { front: '', back: '', type: 'qa' };
      var flipped = !!state.cardStudy.flipped;
      var bar = elm('div', 'ns-study-bar');
      var barText = elm('div', 'ns-study-meta');
      barText.appendChild(elm('b', '', 'Study cards'));
      barText.appendChild(elm('span', '', 'Card ' + (state.cardStudy.index + 1) + ' of ' + order.length + (card.type === 'cloze' ? ' · Fill in the blank' : '')));
      bar.appendChild(barText);
      var barActs = elm('div', 'ns-study-actions');
      barActs.appendChild(paperActionBtn('Shuffle', 'ns-paper-btn', { nsStudyShuffle: '1' }, 'Shuffle flashcards'));
      barActs.appendChild(paperActionBtn('Exit', 'ns-paper-btn', { nsStudyExit: '1' }, 'Exit flashcard study mode'));
      bar.appendChild(barActs);
      body.appendChild(bar);

      var studyCard = elm('button', 'ns-flashcard-study' + (flipped ? ' is-flipped' : ''));
      studyCard.type = 'button';
      studyCard.dataset.nsFlipCard = '1';
      studyCard.setAttribute('aria-label', flipped ? 'Show the question side' : 'Show the answer side');
      studyCard.appendChild(elm('span', 'ns-flash-face-label', flipped ? 'Answer' : (card.type === 'cloze' ? 'Fill in the blank' : 'Question')));
      studyCard.appendChild(elm('span', 'ns-flash-face-text', flipped ? (card.back || 'No answer yet. Exit study to edit this card.') : (card.front || 'No question yet. Exit study to edit this card.')));
      studyCard.appendChild(elm('span', 'ns-flash-hint', 'Click or press Enter to flip'));
      body.appendChild(studyCard);

      var controls = elm('div', 'ns-study-controls');
      controls.appendChild(paperActionBtn('Previous', 'ns-paper-btn', { nsStudyStep: '-1' }, 'Previous flashcard'));
      controls.appendChild(paperActionBtn('Flip', 'ns-paper-btn ns-paper-btn-primary', { nsFlipCard: '1' }, 'Flip flashcard'));
      controls.appendChild(paperActionBtn('Next', 'ns-paper-btn', { nsStudyStep: '1' }, 'Next flashcard'));
      body.appendChild(controls);
      return;
    }

    var deckBar = elm('div', 'ns-deck-bar');
    deckBar.appendChild(elm('b', '', cards.length + (cards.length === 1 ? ' card' : ' cards')));
    deckBar.appendChild(elm('span', '', cards.length ? 'Edit any front or back. Switch Study cards to flip through the deck.' : 'No flashcards yet.'));
    body.appendChild(deckBar);
    if (!cards.length) {
      var empty = elm('div', 'ns-kind-empty');
      empty.appendChild(elm('b', '', 'Build your flashcard deck'));
      empty.appendChild(elm('p', '', 'Press Generate flashcards on the left to turn your source into cards, or add one by hand and fill in the front and back.'));
      empty.appendChild(paperActionBtn('+ Add card', 'ns-add-point ns-add-card', { nsAddCard: '1' }, 'Add a flashcard'));
      body.appendChild(empty);
      return;
    }
    var grid = elm('div', 'ns-cards');
    cards.forEach(function (card, ci) {
      card = card && typeof card === 'object' ? card : { front: '', back: '', type: 'qa' };
      var article = elm('article', 'ns-card');
      article.dataset.nsCard = String(ci);
      var chead = elm('div', 'ns-card-head');
      chead.appendChild(elm('span', 'ns-card-index', 'Card ' + (ci + 1)));
      var typeBtn = paperActionBtn(card.type === 'cloze' ? 'Fill in the blank' : 'Q / A', 'ns-card-type', { nsToggleCardType: String(ci) }, 'Switch card ' + (ci + 1) + ' type', 'Switch between Q/A and fill in the blank');
      chead.appendChild(typeBtn);
      var rmc = elm('button', 'ns-edit-btn', '×');
      rmc.type = 'button'; rmc.dataset.nsRemoveCard = String(ci);
      rmc.setAttribute('aria-label', 'Remove card ' + (ci + 1)); rmc.title = 'Remove card';
      chead.appendChild(rmc);
      article.appendChild(chead);
      article.appendChild(elm('span', 'ns-card-label', 'Front'));
      var front = elm('div', 'ns-card-front', card.front || '');
      front.contentEditable = 'true'; front.spellcheck = false;
      front.dataset.nsField = 'card-front'; front.dataset.nsCard = String(ci);
      front.dataset.nsPlaceholder = card.type === 'cloze' ? 'Sentence with _____ for the missing term' : 'Question or prompt';
      front.setAttribute('role', 'textbox'); front.setAttribute('aria-label', 'Card ' + (ci + 1) + ' front');
      article.appendChild(front);
      article.appendChild(elm('span', 'ns-card-label', 'Back'));
      var back = elm('div', 'ns-card-back', card.back || '');
      back.contentEditable = 'true'; back.spellcheck = false;
      back.dataset.nsField = 'card-back'; back.dataset.nsCard = String(ci);
      back.dataset.nsPlaceholder = 'Answer or missing term';
      back.setAttribute('role', 'textbox'); back.setAttribute('aria-label', 'Card ' + (ci + 1) + ' back');
      article.appendChild(back);
      grid.appendChild(article);
    });
    body.appendChild(grid);
    body.appendChild(paperActionBtn('+ Add card', 'ns-add-point ns-add-card', { nsAddCard: '1' }, 'Add a flashcard'));
  }

  function buildQuizBody(body, content) {
    var questions = Array.isArray(content.questions) ? content.questions : [];
    if (state.quizTry.active) {
      if (!questions.length) {
        state.quizTry.active = false;
        buildQuizBody(body, content);
        return;
      }
      var score = quizScore();
      var bar = elm('div', 'ns-quiz-bar');
      var barText = elm('div', 'ns-study-meta');
      barText.appendChild(elm('b', '', 'Try quiz'));
      barText.appendChild(elm('span', 'ns-quiz-score', score.correct + ' correct · ' + score.answered + ' of ' + score.total + ' answered'));
      bar.appendChild(barText);
      var barActs = elm('div', 'ns-study-actions');
      barActs.appendChild(paperActionBtn('Reset', 'ns-paper-btn', { nsQuizReset: '1' }, 'Reset quiz answers'));
      barActs.appendChild(paperActionBtn('Exit', 'ns-paper-btn', { nsQuizExit: '1' }, 'Exit quiz try mode'));
      bar.appendChild(barActs);
      body.appendChild(bar);
      questions.forEach(function (q, qi) {
        q = q && typeof q === 'object' ? q : { question: '', options: [], answer: 0, explanation: '' };
        var options = Array.isArray(q.options) ? q.options : [];
        var correctIndex = Number(q.answer);
        if (!isFinite(correctIndex) || correctIndex < 0 || correctIndex > 3) correctIndex = 0;
        var hasAnswer = Object.prototype.hasOwnProperty.call(state.quizTry.answers, qi) && state.quizTry.answers[qi] != null;
        var chosen = hasAnswer ? Number(state.quizTry.answers[qi]) : -1;
        var sec = elm('section', 'ns-question ns-question-try');
        sec.dataset.nsQuestion = String(qi);
        var qhead = elm('div', 'ns-question-head');
        qhead.appendChild(elm('span', 'ns-question-num', 'Question ' + (qi + 1)));
        sec.appendChild(qhead);
        sec.appendChild(elm('div', 'ns-question-stem', q.question || 'Untitled question'));
        var opts = elm('div', 'ns-options');
        for (var oi = 0; oi < 4; oi++) {
          var optText = options[oi] == null ? '' : String(options[oi]);
          var cls = 'ns-try-option';
          if (hasAnswer) {
            if (oi === correctIndex) cls += ' is-correct';
            else if (oi === chosen) cls += ' is-wrong';
            else cls += ' is-muted';
          }
          if (oi === chosen) cls += ' is-chosen';
          var btn = elm('button', cls);
          btn.type = 'button';
          btn.dataset.nsTryQuestion = String(qi); btn.dataset.nsTryOption = String(oi);
          btn.setAttribute('aria-pressed', oi === chosen ? 'true' : 'false');
          btn.setAttribute('aria-label', 'Question ' + (qi + 1) + ' option ' + OPTION_LETTERS.charAt(oi) + ': ' + (optText || 'empty option'));
          btn.appendChild(elm('span', 'ns-option-letter', OPTION_LETTERS.charAt(oi)));
          btn.appendChild(elm('span', 'ns-option-text', optText || 'Empty option'));
          opts.appendChild(btn);
        }
        sec.appendChild(opts);
        if (hasAnswer) {
          var ok = chosen === correctIndex;
          var fb = elm('div', 'ns-quiz-feedback' + (ok ? ' is-correct' : ' is-wrong'));
          fb.appendChild(elm('b', '', ok ? 'Correct!' : ('Not quite. The correct answer is ' + OPTION_LETTERS.charAt(correctIndex) + '.')));
          var why = safeText(q.explanation);
          if (why) fb.appendChild(elm('p', 'ns-quiz-explanation', why));
          sec.appendChild(fb);
        }
        body.appendChild(sec);
      });
      return;
    }

    var qbar = elm('div', 'ns-quiz-bar');
    qbar.appendChild(elm('b', '', questions.length + (questions.length === 1 ? ' question' : ' questions')));
    qbar.appendChild(elm('span', '', questions.length ? 'Edit the stem and options, then mark the correct answer.' : 'No quiz questions yet.'));
    body.appendChild(qbar);
    if (!questions.length) {
      var qempty = elm('div', 'ns-kind-empty');
      qempty.appendChild(elm('b', '', 'Build a multiple-choice quiz'));
      qempty.appendChild(elm('p', '', 'Press Generate quiz on the left to build questions from your source, or add a question by hand and fill in four options.'));
      qempty.appendChild(paperActionBtn('+ Add question', 'ns-add-point ns-add-question', { nsAddQuestion: '1' }, 'Add a quiz question'));
      body.appendChild(qempty);
      return;
    }
    var canEdit = !state.quizTry.active;
    questions.forEach(function (q, qi) {
      q = q && typeof q === 'object' ? q : { question: '', options: [], answer: 0, explanation: '' };
      var options = Array.isArray(q.options) ? q.options : [];
      var correctIndex = Number(q.answer);
      if (!isFinite(correctIndex) || correctIndex < 0 || correctIndex > 3) correctIndex = 0;
      var sec = elm('section', 'ns-question');
      sec.dataset.nsQuestion = String(qi);
      var qhead = elm('div', 'ns-question-head');
      qhead.appendChild(elm('span', 'ns-question-num', 'Question ' + (qi + 1)));
      qhead.appendChild(elm('span', 'ns-question-type', 'Multiple choice'));
      var rmq = elm('button', 'ns-edit-btn', '×');
      rmq.type = 'button'; rmq.dataset.nsRemoveQuestion = String(qi);
      rmq.setAttribute('aria-label', 'Remove question ' + (qi + 1)); rmq.title = 'Remove question';
      qhead.appendChild(rmq);
      sec.appendChild(qhead);
      var stem = elm('div', 'ns-question-text', q.question || '');
      stem.contentEditable = 'true'; stem.spellcheck = false;
      stem.dataset.nsField = 'question-text'; stem.dataset.nsQuestion = String(qi);
      stem.dataset.nsPlaceholder = 'Question stem';
      stem.setAttribute('role', 'textbox'); stem.setAttribute('aria-label', 'Question ' + (qi + 1) + ' stem');
      sec.appendChild(stem);
      var opts = elm('div', 'ns-options');
      for (var oi = 0; oi < 4; oi++) {
        var letter = OPTION_LETTERS.charAt(oi);
        var row = elm('div', 'ns-option-row');
        row.appendChild(elm('span', 'ns-option-letter', letter));
        var txt = elm('div', 'ns-option-text', options[oi] == null ? '' : String(options[oi]));
        txt.contentEditable = 'true'; txt.spellcheck = false;
        txt.dataset.nsField = 'option'; txt.dataset.nsQuestion = String(qi); txt.dataset.nsOption = String(oi);
        txt.dataset.nsPlaceholder = 'Option ' + letter;
        txt.setAttribute('role', 'textbox'); txt.setAttribute('aria-label', 'Question ' + (qi + 1) + ' option ' + letter);
        row.appendChild(txt);
        var mark = elm('button', 'ns-correct-btn' + (correctIndex === oi ? ' is-correct' : ''), '✓');
        mark.type = 'button';
        mark.dataset.nsSetCorrectQuestion = String(qi); mark.dataset.nsSetCorrectOption = String(oi);
        mark.setAttribute('aria-pressed', correctIndex === oi ? 'true' : 'false');
        mark.setAttribute('aria-label', 'Mark option ' + letter + ' as correct for question ' + (qi + 1));
        mark.title = correctIndex === oi ? 'Correct answer' : 'Mark option ' + letter + ' as correct';
        row.appendChild(mark);
        opts.appendChild(row);
      }
      sec.appendChild(opts);
      sec.appendChild(elm('span', 'ns-card-label', 'Explanation'));
      var exp = elm('div', 'ns-explanation', q.explanation || '');
      exp.contentEditable = 'true'; exp.spellcheck = false;
      exp.dataset.nsField = 'explanation'; exp.dataset.nsQuestion = String(qi);
      exp.dataset.nsPlaceholder = 'Why this answer is right and tempting alternatives are wrong';
      exp.setAttribute('role', 'textbox'); exp.setAttribute('aria-label', 'Question ' + (qi + 1) + ' explanation');
      sec.appendChild(exp);
      body.appendChild(sec);
    });
    body.appendChild(paperActionBtn('+ Add question', 'ns-add-point ns-add-question', { nsAddQuestion: '1' }, 'Add a quiz question'));
  }

  function buildPaperEl(note) {
    var content = contentOf(note);
    var style = note.style || state.options.style || 'student';
    var paper = note.paper || state.options.paper || 'ruled';
    var kind = note.kind || state.options.kind || 'notes';
    if (!KIND_INFO[kind]) kind = 'notes';
    var wrap = elm('div', 'ns-paper ns-style-' + style + ' ns-paper-' + paper + ' ns-kind-' + kind);
    wrap.id = 'nsPaper';
    var sheet = elm('div', 'ns-sheet');
    sheet.id = 'nsSheet';
    var head = elm('div', 'ns-sheet-head');

    var titlePlaceholder = kind === 'flashcards' ? 'Untitled flashcards' : (kind === 'quiz' ? 'Untitled quiz' : 'Untitled notes');
    var title = elm('div', 'ns-title', content.title || '');
    title.contentEditable = 'true'; title.spellcheck = false; title.id = 'nsTitleEdit';
    title.dataset.nsField = 'title'; title.dataset.nsPlaceholder = titlePlaceholder;
    title.setAttribute('role', 'textbox'); title.setAttribute('aria-label', 'Sheet title');
    head.appendChild(title);

    var subtitle = elm('div', 'ns-subtitle', content.subtitle || '');
    subtitle.contentEditable = 'true'; subtitle.spellcheck = false; subtitle.id = 'nsSubtitleEdit';
    subtitle.dataset.nsField = 'subtitle'; subtitle.dataset.nsPlaceholder = 'A short subtitle or topic';
    subtitle.setAttribute('role', 'textbox'); subtitle.setAttribute('aria-label', 'Sheet subtitle');
    head.appendChild(subtitle);

    var srcLine = elm('div', 'ns-source-line');
    srcLine.appendChild(elm('span', '', kindInfo(kind).source + ' · ' + optionLabel(MODES, note.mode || 'detailed') + ' mode'));
    if (note.source_label) srcLine.appendChild(elm('span', 'ns-source-url', String(note.source_label)));
    head.appendChild(srcLine);
    sheet.appendChild(head);

    var body = elm('div', 'ns-sheet-body');
    if (kind === 'flashcards') buildFlashcardBody(body, content);
    else if (kind === 'quiz') buildQuizBody(body, content);
    else buildNotesBody(body, content);
    sheet.appendChild(body);
    wrap.appendChild(sheet);
    attachPaperEvents(wrap);
    return wrap;
  }

  function attachPaperEvents(paper) {
    paper.addEventListener('click', function (e) {
      var target = e.target;
      if (!target || !target.closest) return;
      var addBtn = target.closest('[data-ns-add-point]');
      if (addBtn) { e.preventDefault(); addPoint(Number(addBtn.dataset.nsAddPoint)); return; }
      var rmPoint = target.closest('[data-ns-remove-point]');
      if (rmPoint) { e.preventDefault(); removePoint(Number(rmPoint.dataset.nsSection), Number(rmPoint.dataset.nsRemovePoint)); return; }
      var rmSec = target.closest('[data-ns-remove-section]');
      if (rmSec) { e.preventDefault(); removeSection(Number(rmSec.dataset.nsRemoveSection)); return; }
      var addCardBtn = target.closest('[data-ns-add-card]');
      if (addCardBtn) { e.preventDefault(); addCard(); return; }
      var rmCard = target.closest('[data-ns-remove-card]');
      if (rmCard) { e.preventDefault(); removeCard(Number(rmCard.dataset.nsRemoveCard)); return; }
      var typeBtn = target.closest('[data-ns-toggle-card-type]');
      if (typeBtn) { e.preventDefault(); toggleCardType(Number(typeBtn.dataset.nsToggleCardType)); return; }
      var flipBtn = target.closest('[data-ns-flip-card]');
      if (flipBtn) { e.preventDefault(); flipCardStudy(); return; }
      var stepBtn = target.closest('[data-ns-study-step]');
      if (stepBtn) { e.preventDefault(); cardStudyStep(Number(stepBtn.dataset.nsStudyStep)); return; }
      var shuffleBtn = target.closest('[data-ns-study-shuffle]');
      if (shuffleBtn) { e.preventDefault(); shuffleCardStudy(); return; }
      var exitStudyBtn = target.closest('[data-ns-study-exit]');
      if (exitStudyBtn) { e.preventDefault(); exitCardStudy(); return; }
      var addQBtn = target.closest('[data-ns-add-question]');
      if (addQBtn) { e.preventDefault(); addQuestion(); return; }
      var rmQBtn = target.closest('[data-ns-remove-question]');
      if (rmQBtn) { e.preventDefault(); removeQuestion(Number(rmQBtn.dataset.nsRemoveQuestion)); return; }
      var correctBtn = target.closest('[data-ns-set-correct-question]');
      if (correctBtn) { e.preventDefault(); setCorrectOption(Number(correctBtn.dataset.nsSetCorrectQuestion), Number(correctBtn.dataset.nsSetCorrectOption)); return; }
      var tryOpt = target.closest('[data-ns-try-option]');
      if (tryOpt) { e.preventDefault(); answerQuizQuestion(Number(tryOpt.dataset.nsTryQuestion), Number(tryOpt.dataset.nsTryOption)); return; }
      var resetBtn = target.closest('[data-ns-quiz-reset]');
      if (resetBtn) { e.preventDefault(); resetQuizTry(); return; }
      var exitQuizBtn = target.closest('[data-ns-quiz-exit]');
      if (exitQuizBtn) { e.preventDefault(); exitQuizTry(); return; }
    });
    paper.addEventListener('input', function (e) {
      var target = e.target;
      if (!target || !target.isContentEditable || !state.current) return;
      var content = contentOf(state.current);
      var field = target.dataset.nsField;
      var text = target.textContent || '';
      if (field === 'title') {
        content.title = clampEditedText(target, text, 140, 'Sheet titles');
        state.current.title = content.title;
        var prev = document.getElementById('nsPreviewTitle');
        var tKind = state.current.kind || 'notes';
        var fallback = tKind === 'flashcards' ? 'Untitled flashcards' : (tKind === 'quiz' ? 'Untitled quiz' : 'Untitled notes');
        if (prev) prev.textContent = content.title || fallback;
      } else if (field === 'subtitle') {
        content.subtitle = clampEditedText(target, text, 240, 'Subtitles');
        state.current.subtitle = content.subtitle;
      } else if (field === 'heading') {
        var si = Number(target.dataset.nsSection);
        if (content.sections[si]) content.sections[si].heading = clampEditedText(target, text, 140, 'Section headings');
      } else if (field === 'point') {
        var si2 = Number(target.dataset.nsSection), pi = Number(target.dataset.nsPoint);
        if (content.sections[si2]) {
          if (!Array.isArray(content.sections[si2].points)) content.sections[si2].points = [];
          content.sections[si2].points[pi] = clampEditedText(target, text, 620, 'Note points');
        }
      } else if (field === 'card-front' || field === 'card-back') {
        var ci = Number(target.dataset.nsCard);
        if (content.cards[ci]) {
          if (field === 'card-front') content.cards[ci].front = clampEditedText(target, text, 420, 'Card fronts');
          else content.cards[ci].back = clampEditedText(target, text, 420, 'Card backs');
        }
      } else if (field === 'question-text') {
        var qi = Number(target.dataset.nsQuestion);
        if (content.questions[qi]) content.questions[qi].question = clampEditedText(target, text, 520, 'Question stems');
      } else if (field === 'option') {
        var qi2 = Number(target.dataset.nsQuestion), oi = Number(target.dataset.nsOption);
        if (content.questions[qi2]) {
          if (!Array.isArray(content.questions[qi2].options)) content.questions[qi2].options = ['', '', '', ''];
          content.questions[qi2].options[oi] = clampEditedText(target, text, 240, 'Options');
        }
      } else if (field === 'explanation') {
        var qi3 = Number(target.dataset.nsQuestion);
        if (content.questions[qi3]) content.questions[qi3].explanation = clampEditedText(target, text, 900, 'Explanations');
      }
      bumpEdit();
    });
    paper.addEventListener('keydown', function (e) {
      var target = e.target;
      if (!target || !target.isContentEditable) return;
      if (e.key === 'Escape') { e.preventDefault(); target.blur(); return; }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        var field = target.dataset.nsField;
        if (field === 'point') {
          addPoint(Number(target.dataset.nsSection), Number(target.dataset.nsPoint) + 1);
        } else if (field === 'card-front') {
          var cardEl = target.closest('.ns-card');
          var backEl = cardEl && cardEl.querySelector('.ns-card-back');
          if (backEl) { try { backEl.focus({ preventScroll: true }); } catch (err) { backEl.focus(); } caretToEnd(backEl); }
          else target.blur();
        } else {
          target.blur();
        }
      }
    });
    paper.addEventListener('paste', function (e) {
      var target = e.target;
      if (!target || !target.isContentEditable) return;
      var cd = e.clipboardData || window.clipboardData;
      if (!cd) return;
      e.preventDefault();
      var text = String(cd.getData('text/plain') || '').replace(/[\r\n]+/g, ' ');
      try {
        if (document.queryCommandSupported && document.queryCommandSupported('insertText')) document.execCommand('insertText', false, text);
        else {
          var sel = window.getSelection();
          if (sel && sel.rangeCount) { var range = sel.getRangeAt(0); range.deleteContents(); range.insertNode(document.createTextNode(text)); range.collapse(false); }
        }
      } catch (err) {}
      target.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  function buildSavedSection() {
    var sec = elm('section', 'ns-saved');
    var head = elm('div', 'ns-saved-head');
    var left = elm('div', '');
    left.appendChild(elm('span', 'ns-kicker', 'Library'));
    left.appendChild(elm('h2', '', 'Saved sheets'));
    head.appendChild(left);
    head.appendChild(elm('span', 'ns-saved-count', state.notes.length + (state.notes.length === 1 ? ' sheet' : ' sheets')));
    sec.appendChild(head);
    if (!state.notes.length) {
      sec.appendChild(elm('div', 'ns-saved-empty', 'No saved sheets yet. Generate your first handwritten note above and it will collect here for later editing and export.'));
      return sec;
    }
    var grid = elm('div', 'ns-saved-grid');
    state.notes.forEach(function (note) {
      var card = elm('article', 'ns-note-card');
      card.dataset.noteId = String(note.id);
      var top = elm('div', 'ns-note-card-top');
      top.appendChild(elm('span', 'ns-chip', kindLabel(note.kind)));
      top.appendChild(elm('span', 'ns-chip', optionLabel(MODES, note.mode || 'detailed')));
      card.appendChild(top);
      card.appendChild(elm('h3', 'ns-note-title', noteTitle(note)));
      if (note.subtitle) card.appendChild(elm('p', 'ns-note-sub', note.subtitle));
      var metaBits = [];
      var sInfo = styleInfo(note.style);
      metaBits.push(sInfo.label + ' hand');
      metaBits.push(optionLabel(PAPERS, note.paper || 'ruled'));
      if (note.kind === 'flashcards') {
        var savedCards = (note.content && Array.isArray(note.content.cards)) ? note.content.cards.length : 0;
        metaBits.push(savedCards + (savedCards === 1 ? ' card' : ' cards'));
      } else if (note.kind === 'quiz') {
        var savedQs = (note.content && Array.isArray(note.content.questions)) ? note.content.questions.length : 0;
        metaBits.push(savedQs + (savedQs === 1 ? ' question' : ' questions'));
      }
      if (note.source_label) metaBits.push(String(note.source_label).slice(0, 34));
      if (note.updated_at) metaBits.push(timeLabel(note.updated_at));
      card.appendChild(elm('p', 'ns-note-meta', metaBits.join(' · ')));
      var actions = elm('div', 'ns-note-actions');
      actions.appendChild(mkBtn('Open', 'pg-btn is-sm is-primary', function () { openNoteById(note.id); }, { id: 'nsOpenNote' + String(note.id), ariaLabel: 'Open notes sheet ' + noteTitle(note) }));
      var del = mkBtn('Delete', 'pg-btn is-sm', function (e) { deleteNoteById(note, e.currentTarget); }, { ariaLabel: 'Delete notes sheet ' + noteTitle(note) });
      del.dataset.nsDeleteNote = String(note.id);
      actions.appendChild(del);
      card.appendChild(actions);
      grid.appendChild(card);
    });
    sec.appendChild(grid);
    return sec;
  }

  /* ── Copy and study handoff ─────────────────────────────────────────── */
  function copyCurrentNote() {
    if (!state.current) return;
    var text = plainText(state.current);
    if (!text) return;
    var done = function (ok) { toastMsg(ok ? 'Notes copied' : 'Could not copy notes'); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }).catch(function () { fallbackCopy(text, done); });
    } else fallbackCopy(text, done);
  }
  function fallbackCopy(text, done) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text; ta.setAttribute('readonly', 'true'); ta.style.position = 'fixed'; ta.style.left = '-9999px';
      document.body.appendChild(ta); ta.select();
      var ok = false; try { ok = document.execCommand('copy'); } catch (e) {}
      document.body.removeChild(ta); done(ok);
    } catch (e) { done(false); }
  }

  function sendNoteToReview() {
    if (!state.current || state.studyBusy) return;
    var note = state.current;
    state.studyBusy = true;
    renderPage();
    flushNoteSave().then(function () {
      return fetch('/api/notes/' + encodeURIComponent(String(note.id)) + '/review', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); });
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not send this to Review.'));
      var added = Number(res.data.added) || 0, total = Number(res.data.total) || 0;
      state.studyBusy = false;
      renderPage();
      if (res.data.summary && typeof updateReviewBadgeFromSummary === 'function') updateReviewBadgeFromSummary(res.data.summary);
      else { try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e) {} }
      toastMsg(added > 0 ? ('Added ' + added + ' of ' + total + ' to Review.') : ('Already in Review (' + total + ' items).'));
    }).catch(function (e) {
      state.studyBusy = false;
      renderPage();
      toastMsg((e && e.message) ? String(e.message) : 'Could not send this to Review.');
    });
  }

  function handoffToTutor(kind) {
    if (!state.current || state.studyBusy) return;
    var note = state.current;
    state.studyBusy = true;
    renderPage();
    flushNoteSave().then(function () {
      return fetch('/api/notes/' + encodeURIComponent(String(note.id)) + '/study', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); });
    }).then(function (res) {
      if (!res.ok || !res.data || !res.data.ok) throw new Error(apiError(res.data, 'Could not prepare your notes for Zivo.'));
      var doc = res.data.document || {};
      var nKind = note.kind || 'notes';
      var sourceLabel = nKind === 'flashcards' ? 'this flashcard deck' : (nKind === 'quiz' ? 'this quiz' : 'this handwritten note');
      var prompts = {
        quiz: 'Quiz me on ' + sourceLabel + ' with one quick check.',
        flashcards: 'Make flashcards from ' + sourceLabel + ' so I can practice active recall.',
        explain: 'Explain the key ideas in ' + sourceLabel + ' simply.'
      };
      var prompt = prompts[kind] || prompts.quiz;
      state.studyBusy = false;
      renderPage();
      if (typeof navigatePage === 'function') navigatePage('tutor', { noFocus: true });
      try { if (window.ZivoListen && ZivoListen.state().playing) ZivoListen.pause(); } catch (e) {}
      try { hideWelcome(); } catch (e) {}
      try {
        addUser(prompt, { attachments: [{ document_id: doc.document_id || doc.id, filename: doc.filename, chars: doc.chars, format: 'txt', preview: doc.preview || '' }] });
        scrollDown();
      } catch (e) {}
      try { doChat({ text: prompt, attachments: [doc.document_id || doc.id] }, { noAttachments: true }); } catch (e) {}
    }).catch(function (e) {
      state.studyBusy = false;
      renderPage();
      toastMsg((e && e.message) ? String(e.message) : 'Could not prepare your notes for Zivo.');
    });
  }

  /* ── Canvas rendering for PNG and PDF export ────────────────────────── */
  function wrapLines(ctx, text, maxW, font) {
    ctx.font = font;
    var words = String(text == null ? '' : text).replace(/\s+/g, ' ').trim().split(' ').filter(Boolean);
    if (!words.length) return [];
    var lines = [], cur = '';
    function addWord(word) {
      if (!cur) {
        if (ctx.measureText(word).width <= maxW) { cur = word; return; }
        var part = '';
        for (var i = 0; i < word.length; i++) {
          var next = part + word[i];
          if (part && ctx.measureText(next).width > maxW) { lines.push(part); part = word[i]; }
          else part = next;
        }
        cur = part;
        return;
      }
      var test = cur + ' ' + word;
      if (ctx.measureText(test).width <= maxW) { cur = test; return; }
      lines.push(cur); cur = '';
      addWord(word);
    }
    words.forEach(addWord);
    if (cur) lines.push(cur);
    return lines;
  }

  function drawPaperBackground(ctx, paper, W, H) {
    ctx.fillStyle = paper.bg || '#fffdf7';
    ctx.fillRect(0, 0, W, H);
    if (paper.id === 'grid') {
      ctx.strokeStyle = paper.grid; ctx.lineWidth = 1.5;
      for (var x = 0; x <= W; x += paper.gridSize) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
      for (var y = 0; y <= H; y += paper.gridSize) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
      return;
    }
    if (paper.id === 'dotted') {
      ctx.fillStyle = paper.dot;
      for (var dx = 22; dx <= W; dx += paper.dotStep) {
        for (var dy = 22; dy <= H; dy += paper.dotStep) {
          ctx.beginPath(); ctx.arc(dx, dy, 2.2, 0, Math.PI * 2); ctx.fill();
        }
      }
      return;
    }
    if (paper.lineGap) {
      ctx.strokeStyle = paper.line || 'rgba(110,143,190,0.25)'; ctx.lineWidth = 1.5;
      var startY = 142;
      for (var ly = startY; ly < H - 34; ly += paper.lineGap) {
        ctx.beginPath(); ctx.moveTo(0, ly); ctx.lineTo(W, ly); ctx.stroke();
      }
    }
    if (paper.marginX) {
      ctx.strokeStyle = paper.margin || 'rgba(225,105,100,0.38)'; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(paper.marginX, 0); ctx.lineTo(paper.marginX, H); ctx.stroke();
    }
    if (paper.id === 'cornell') {
      var cueX = Math.round(W * paper.cueW);
      ctx.strokeStyle = paper.margin || 'rgba(218,108,100,0.45)'; ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.moveTo(cueX, 0); ctx.lineTo(cueX, H); ctx.stroke();
      ctx.fillStyle = 'rgba(160,90,82,0.78)';
      ctx.font = '800 19px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
      ctx.textAlign = 'left'; ctx.textBaseline = 'top';
      ctx.fillText('CUES', 46, 54);
    }
  }

  function renderNotePages(note) {
    var style = styleInfo(note.style);
    var paper = paperInfo(note.paper);
    var content = note.content || { title: '', subtitle: '', sections: [] };
    var W = 1240, H = 1754;
    var measure = document.createElement('canvas').getContext('2d');
    if (!measure) throw new Error('Canvas is not available in this browser.');

    var bodyLeft = paper.id === 'cornell' ? Math.round(W * (paper.cueW || 0.27)) + 40 : (paper.leftPad || 90);
    var bodyRight = W - (paper.rightPad || 86);
    var bodyTopDefault = paper.topPad || 94;
    var bottomLimit = H - (paper.bottomPad || 96);
    var twoCol = !!paper.columns;
    var colGap = paper.colGap || 48;
    var colW = twoCol ? (bodyRight - bodyLeft - colGap) / 2 : (bodyRight - bodyLeft);
    if (colW < 240) { twoCol = false; colW = bodyRight - bodyLeft; }

    var titleWeight = style.titleWeight || 600;
    var bodyWeight = style.bodyWeight || 400;
    var headFont = titleWeight + ' ' + style.heading + 'px ' + style.family;
    var bodyFont = bodyWeight + ' ' + style.body + 'px ' + style.family;
    var titleFont = titleWeight + ' ' + style.title + 'px ' + style.family;
    var subFont = bodyWeight + ' ' + Math.round(style.body * 0.95) + 'px ' + style.family;
    var metaFont = '700 19px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    var footerFont = '700 20px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    var headingLH = style.heading * 1.28;
    var bodyLH = style.body * style.line;
    var titleLH = style.title * 1.12;
    var subLH = Math.round(style.body * 0.95) * 1.45;

    var pages = [];
    function makePage() {
      var canvas = document.createElement('canvas');
      canvas.width = W; canvas.height = H;
      var ctx = canvas.getContext('2d');
      ctx.textBaseline = 'top';
      ctx.textAlign = 'left';
      drawPaperBackground(ctx, paper, W, H);
      return { canvas: canvas, ctx: ctx };
    }
    var first = makePage();
    pages.push(first);
    var current = first;
    var col = 0;
    var colTop = bodyTopDefault;
    var y = bodyTopDefault;
    function pageCtx() { return current.ctx; }
    function colX(c) {
      if (!twoCol) return bodyLeft;
      return bodyLeft + c * (colW + colGap);
    }
    function nextColumn() {
      if (twoCol && col === 0) { col = 1; y = colTop; return; }
      current = makePage();
      pages.push(current);
      if (pages.length > MAX_PDF_PAGES) throw new Error('That sheet is too long to export. Trim a few points and try again.');
      col = 0;
      colTop = bodyTopDefault;
      y = colTop;
    }

    // First page header: title, subtitle, source/meta line and highlighter rule.
    var headerX = bodyLeft;
    var headerW = bodyRight - bodyLeft;
    var ctx0 = current.ctx;
    var titleLines = wrapLines(measure, content.title || 'Untitled notes', headerW, titleFont);
    if (!titleLines.length) titleLines = ['Untitled notes'];
    ctx0.fillStyle = style.ink;
    ctx0.font = titleFont;
    titleLines.slice(0, 4).forEach(function (line) {
      ctx0.fillText(line, headerX, y);
      y += titleLH;
    });
    if (content.subtitle) {
      var subLines = wrapLines(measure, content.subtitle, headerW, subFont);
      subLH = Math.round(style.body * 0.95) * 1.52;
      ctx0.fillStyle = style.ink;
      ctx0.globalAlpha = 0.8;
      ctx0.font = subFont;
      subLines.slice(0, 4).forEach(function (line) { ctx0.fillText(line, headerX, y); y += subLH; });
      ctx0.globalAlpha = 1;
      y += 6;
    }
    // Meta line in a clean UI font so source metadata stays legible on every hand.
    var kind = note.kind || 'notes';
    var metaKind = { revision: 'REVISION SHEET', flashcards: 'FLASHCARDS', quiz: 'QUIZ' }[kind] || 'HANDWRITTEN NOTES';
    var metaText = metaKind + '  ·  ' + optionLabel(MODES, note.mode || 'detailed').toUpperCase() + ' MODE' + (note.source_label ? '  ·  ' + String(note.source_label).toUpperCase() : '');
    ctx0.font = metaFont;
    ctx0.fillStyle = style.head;
    ctx0.globalAlpha = 0.78;
    var metaLines = wrapLines(measure, metaText, headerW, metaFont);
    metaLines.slice(0, 2).forEach(function (line) { ctx0.fillText(line, headerX, y); y += 26; });
    ctx0.globalAlpha = 1;
    y += 12;
    // Highlighter stroke under the header.
    var hlW = Math.min(headerW * 0.26, 260);
    ctx0.fillStyle = style.accent;
    ctx0.fillRect(headerX, y, hlW, 10);
    y += 34;
    if (y > bottomLimit - 120) y = bottomLimit - 120;
    colTop = y;

    // Feed sections into columns/pages. Flashcards and quizzes are printed as
    // clean study sheets for PNG/PDF export while staying interactive on screen.
    var sections = Array.isArray(content.sections) ? content.sections : [];
    if (kind === 'flashcards') {
      sections = (Array.isArray(content.cards) ? content.cards : []).map(function (card, idx) {
        if (!card || typeof card !== 'object') return null;
        var front = safeText(card.front), back = safeText(card.back);
        if (!front && !back) return null;
        return {
          heading: 'Card ' + (idx + 1) + (card.type === 'cloze' ? ' · Fill in the blank' : ''),
          points: [front, 'Answer: ' + back]
        };
      }).filter(Boolean);
    } else if (kind === 'quiz') {
      sections = (Array.isArray(content.questions) ? content.questions : []).map(function (q, idx) {
        if (!q || typeof q !== 'object') return null;
        var stem = safeText(q.question);
        var opts = Array.isArray(q.options) ? q.options : [];
        if (!stem && !opts.some(function (o) { return safeText(o); })) return null;
        var points = [];
        opts.slice(0, 4).forEach(function (opt, oi) {
          var clean = safeText(opt);
          if (clean) points.push(OPTION_LETTERS.charAt(oi) + '. ' + clean);
        });
        var ans = Number(q.answer);
        if (isFinite(ans) && ans >= 0 && ans < 4) points.push('Answer: ' + OPTION_LETTERS.charAt(ans));
        var why = safeText(q.explanation);
        if (why) points.push('Why: ' + why);
        return { heading: 'Question ' + (idx + 1) + '. ' + stem, points: points };
      }).filter(Boolean);
    }
    var hasAny = false;
    sections.forEach(function (section, si) {
      if (!section || typeof section !== 'object') return;
      var heading = safeText(section.heading);
      var points = (Array.isArray(section.points) ? section.points : []).map(safeText).filter(Boolean);
      if (!heading && !points.length) return;
      hasAny = true;
      var x = colX(col);
      var headLines = heading ? wrapLines(measure, heading, colW - 24, headFont) : [];
      var headH = headLines.length ? headLines.length * headingLH + 12 : 0;
      var firstPointLines = points.length ? wrapLines(measure, points[0], colW - 36, bodyFont) : [];
      var firstBlock = firstPointLines.length ? Math.min(bodyLH, firstPointLines.length * bodyLH) : 0;
      if (headH + firstBlock > 0 && y + Math.min(headH + firstBlock, headH + bodyLH) > bottomLimit) {
        if (!(y === colTop && col === 0 && twoCol) && y > colTop) nextColumn();
      }
      x = colX(col);
      var ctx = pageCtx();
      if (headLines.length) {
        ctx.font = headFont;
        headLines.forEach(function (line, li) {
          if (y + headingLH > bottomLimit) { nextColumn(); x = colX(col); ctx = pageCtx(); ctx.font = headFont; }
          if (li === 0) {
            var lw = Math.min(colW - 12, ctx.measureText(line).width + 16);
            ctx.fillStyle = style.accent;
            ctx.fillRect(x - 5, y + headingLH * 0.58, lw, headingLH * 0.34);
          }
          ctx.fillStyle = style.head;
          ctx.fillText(line, x, y);
          y += headingLH;
        });
        y += 11;
      }
      points.forEach(function (point) {
        var lines = wrapLines(measure, point, colW - 36, bodyFont);
        if (!lines.length) return;
        if (y + bodyLH > bottomLimit) { nextColumn(); x = colX(col); ctx = pageCtx(); }
        x = colX(col); ctx = pageCtx();
        // bullet aligned with the first line
        ctx.fillStyle = style.head;
        ctx.beginPath(); ctx.arc(x + 10, y + bodyLH * 0.52, 5.2, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = style.ink;
        ctx.font = bodyFont;
        lines.forEach(function (line) {
          if (y + bodyLH > bottomLimit) {
            nextColumn(); x = colX(col); ctx = pageCtx();
            ctx.fillStyle = style.ink; ctx.font = bodyFont;
          }
          ctx.fillText(line, x + 31, y);
          y += bodyLH;
        });
        y += 9;
      });
      y += 19;
    });

    if (!hasAny) {
      current.ctx.fillStyle = style.ink;
      current.ctx.globalAlpha = 0.7;
      current.ctx.font = bodyFont;
      current.ctx.fillText('Add a point or section on the sheet to start writing.', colX(col), y);
      current.ctx.globalAlpha = 1;
    }

    // Footers on every page.
    pages.forEach(function (page, idx) {
      var ctx = page.ctx;
      ctx.font = footerFont;
      ctx.fillStyle = style.ink;
      ctx.globalAlpha = 0.52;
      ctx.textBaseline = 'alphabetic';
      ctx.textAlign = 'left';
      ctx.fillText('Zivo Notes', 86, H - 46);
      ctx.textAlign = 'right';
      ctx.fillText(String(idx + 1) + ' / ' + String(pages.length), W - 86, H - 46);
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.globalAlpha = 1;
    });
    return { pages: pages, width: W, height: H, style: style, paper: paper };
  }

  function canvasToBlob(canvas, type, quality) {
    return new Promise(function (resolve, reject) {
      try {
        canvas.toBlob(function (blob) { if (blob) resolve(blob); else reject(new Error('Could not build the export image.')); }, type, quality);
      } catch (e) { reject(e); }
    });
  }

  function composePng(pages, W, H) {
    var pad = 26, gap = 28;
    var out = document.createElement('canvas');
    out.width = W + pad * 2;
    out.height = pages.length * H + Math.max(0, pages.length - 1) * gap + pad * 2;
    var ctx = out.getContext('2d');
    ctx.fillStyle = '#f2f3f5';
    ctx.fillRect(0, 0, out.width, out.height);
    pages.forEach(function (page, i) {
      var x = pad, y = pad + i * (H + gap);
      ctx.save();
      ctx.shadowColor = 'rgba(15,23,42,0.22)'; ctx.shadowBlur = 26; ctx.shadowOffsetY = 9;
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(x, y, W, H);
      ctx.restore();
      ctx.drawImage(page.canvas, x, y);
    });
    return canvasToBlob(out, 'image/png');
  }

  function bytesFromDataUrl(dataUrl) {
    var raw = atob(String(dataUrl).split(',')[1] || '');
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  }

  function buildPdfBlob(images, W, H) {
    var pageW = 595.28, pageH = 841.89;
    var enc = new TextEncoder();
    var chunks = [], len = 0;
    function push(data) {
      var bytes = (typeof data === 'string') ? enc.encode(data) : data;
      chunks.push(bytes); len += bytes.length;
    }
    var offsets = {};
    function startObj(id) { offsets[id] = len; push(String(id) + ' 0 obj\n'); }
    function endObj() { push('endobj\n'); }
    push('%PDF-1.4\n');
    push(new Uint8Array([0x25, 0xE2, 0xE3, 0xCF, 0xD3, 0x0A]));
    var n = images.length;
    var kids = [];
    for (var i = 0; i < n; i++) kids.push(String(3 + i * 3) + ' 0 R');
    startObj(1); push('<< /Type /Catalog /Pages 2 0 R >>\n'); endObj();
    startObj(2); push('<< /Type /Pages /Kids [' + kids.join(' ') + '] /Count ' + n + ' >>\n'); endObj();
    for (var p = 0; p < n; p++) {
      var pageId = 3 + p * 3, contentId = 4 + p * 3, imgId = 5 + p * 3;
      startObj(pageId);
      push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ' + pageW + ' ' + pageH + '] /Resources << /XObject << /Im' + p + ' ' + imgId + ' 0 R >> >> /Contents ' + contentId + ' 0 R >>\n');
      endObj();
      var content = 'q ' + pageW + ' 0 0 ' + pageH + ' 0 0 cm /Im' + p + ' Do Q\n';
      startObj(contentId);
      push('<< /Length ' + enc.encode(content).length + ' >>\nstream\n');
      push(content);
      push('endstream\n');
      endObj();
      var img = images[p];
      startObj(imgId);
      push('<< /Type /XObject /Subtype /Image /Width ' + W + ' /Height ' + H + ' /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ' + img.length + ' >>\nstream\n');
      push(img);
      push('\nendstream\n');
      endObj();
    }
    var xrefOffset = len;
    var count = n * 3 + 3;
    var xref = 'xref\n0 ' + count + '\n0000000000 65535 f \n';
    for (var id = 1; id < count; id++) xref += String(offsets[id] || 0).padStart(10, '0') + ' 00000 n \n';
    push(xref);
    push('trailer\n<< /Size ' + count + ' /Root 1 0 R >>\nstartxref\n' + xrefOffset + '\n%%EOF\n');
    var out = new Uint8Array(len);
    var pos = 0;
    chunks.forEach(function (c) { out.set(c, pos); pos += c.length; });
    return new Blob([out], { type: 'application/pdf' });
  }

  function downloadBlob(blob, filename) {
    try {
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url; a.download = filename;
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { try { document.body.removeChild(a); } catch (e) {} URL.revokeObjectURL(url); }, 400);
    } catch (e) { toastMsg('Could not start the download.'); }
  }

  function exportPng() {
    if (!state.current) return Promise.resolve(false);
    try {
      var layout = renderNotePages(state.current);
      return composePng(layout.pages, layout.width, layout.height).then(function (blob) {
        var filename = 'zivo-notes-' + slugify(noteTitle(state.current)) + '-' + stamp() + '.png';
        downloadBlob(blob, filename);
        toastMsg('PNG downloaded');
        return true;
      }).catch(function (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not export PNG.'); return false; });
    } catch (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not export PNG.'); return Promise.resolve(false); }
  }

  function exportPdf() {
    if (!state.current) return Promise.resolve(false);
    var layout;
    try { layout = renderNotePages(state.current); }
    catch (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not export PDF.'); return Promise.resolve(false); }
    var jobs = layout.pages.map(function (page) {
      return canvasToBlob(page.canvas, 'image/jpeg', 0.9).then(function (blob) {
        return blob.arrayBuffer().then(function (buf) { return new Uint8Array(buf); });
      });
    });
    return Promise.all(jobs).then(function (images) {
      var pdf = buildPdfBlob(images, layout.width, layout.height);
      var filename = 'zivo-notes-' + slugify(noteTitle(state.current)) + '-' + stamp() + '.pdf';
      downloadBlob(pdf, filename);
      toastMsg('PDF downloaded');
      return true;
    }).catch(function (e) { toastMsg((e && e.message) ? String(e.message) : 'Could not export PDF.'); return false; });
  }

  window.ZivoNotes = {
    load: loadNotesPage,
    generate: generateNow,
    cancel: cancelNotesJob,
    saveNow: saveCurrentNote,
    newSheet: newBlankSheet,
    copyText: function () { return state.current ? plainText(state.current) : ''; },
    exportPng: exportPng,
    exportPdf: exportPdf,
    pageCount: function () { try { return state.current ? renderNotePages(state.current).pages.length : 0; } catch (e) { return 0; } },
    state: function () {
      return {
        loaded: state.loaded, loading: state.loading, error: state.error, busy: state.busy,
        status: state.status, statusErr: state.statusErr, jobId: state.jobId,
        saving: state.saving, dirty: state.dirty, saveError: state.saveError,
        uploadBusy: state.uploadBusy, fileStatus: state.fileStatus, fileErr: state.fileErr,
        sourceTab: state.draftSource.tab, source: Object.assign({}, state.draftSource),
        options: Object.assign({}, state.options),
        notes: state.notes.map(function (n) { return { id: n.id, title: noteTitle(n), kind: n.kind, style: n.style, paper: n.paper, mode: n.mode, updated_at: n.updated_at, source_label: n.source_label, cards: (n.content && Array.isArray(n.content.cards) ? n.content.cards.length : 0), questions: (n.content && Array.isArray(n.content.questions) ? n.content.questions.length : 0) }; }),
        docs: state.docs.slice(),
        current: state.current ? { id: state.current.id, title: noteTitle(state.current), subtitle: state.current.subtitle, kind: state.current.kind, style: state.current.style, paper: state.current.paper, mode: state.current.mode, source_kind: state.current.source_kind, source_label: state.current.source_label, source_url: state.current.source_url, sections: (state.current.content && state.current.content.sections || []).length, cards: (state.current.content && Array.isArray(state.current.content.cards) ? state.current.content.cards.length : 0), questions: (state.current.content && Array.isArray(state.current.content.questions) ? state.current.content.questions.length : 0), updated_at: state.current.updated_at } : null,
        studyActive: !!state.cardStudy.active, studyIndex: state.cardStudy.index, studyFlipped: !!state.cardStudy.flipped, studyOrder: (state.cardStudy.order || []).slice(),
        quizActive: !!state.quizTry.active, quizAnswers: Object.assign({}, state.quizTry.answers),
        studyBusy: state.studyBusy
      };
    },
    open: openNoteById
  };

  window.addEventListener('zivo-i18n-changed', function () {
    if (document.body && document.body.dataset.page === 'notes') renderPage();
  });

  window.addEventListener('beforeunload', function (e) {
    if (!state.dirty && !state.saving && !state.saveError) return;
    saveNoteKeepalive();
    e.preventDefault();
    e.returnValue = '';
    return '';
  });
  window.addEventListener('pagehide', function () { saveNoteKeepalive(); });
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') saveNoteKeepalive();
  });

  if (document.body && document.body.dataset.page === 'notes') loadNotesPage();
  document.addEventListener('DOMContentLoaded', function () {
    if (document.body && document.body.dataset.page === 'notes' && !state.loaded && !state.loading) loadNotesPage();
  });
})();
