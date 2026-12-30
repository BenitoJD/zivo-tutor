/* Zivo companion: welcome back, gentle check-in, Our path sheet, Our notes, callbacks. */
(function () {
  if (window.ZivoCompanion && window.ZivoCompanion.__installed) return;
  var CP = { __installed: true };
  var snap = null;
  var activePath = null;
  var activeArchive = [];
  var activeSid = '';
  var modal = null;
  var checkinDraft = { energy: '', minutes: 0 };
  var shownNudges = {};
  var todayTimer = 0;
  var pathShowAll = false;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function btn(label, cls, onClick, attrs) {
    var b = el('button', cls || 'cp-btn', label);
    b.type = 'button';
    if (attrs && typeof attrs === 'object') Object.keys(attrs).forEach(function (k) { b.setAttribute(k, attrs[k]); });
    if (typeof onClick === 'function') b.addEventListener('click', function (ev) {
      if (ev && ev.stopPropagation) ev.stopPropagation();
      try { onClick(ev, b); } catch (e) {}
    });
    return b;
  }
  function clean(s, limit) {
    s = String(s == null ? '' : s).replace(/[\u2012\u2013\u2014\u2015]/g, '-').replace(/\s+/g, ' ').trim();
    return limit && s.length > limit ? s.slice(0, limit) : s;
  }
  function safeJson(r) { return r.json().catch(function () { return {}; }); }
  function api(action, payload) {
    var body = Object.assign({ action: action }, payload || {});
    return fetch('/api/companion', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(safeJson).catch(function () { return { ok: false }; });
  }
  function fetchSnapshot() {
    return fetch('/api/companion', { credentials: 'same-origin', cache: 'no-store' })
      .then(safeJson).then(function (d) {
        if (d && d.ok) snap = d;
        return d || {};
      }).catch(function () { return {}; });
  }
  function currentSid() {
    try { if (activeSid) return activeSid; } catch (e) {}
    try { if (typeof window.sessionId === 'string' && window.sessionId) return window.sessionId; } catch (e) {}
    try { if (typeof sessionId === 'string' && sessionId) return sessionId; } catch (e) {}
    return '';
  }
  function ask(text, itemId) {
    var t = clean(text, 400);
    if (!t) return;
    try {
      if (typeof window.askFollowUp === 'function') {
        window.askFollowUp(t, itemId ? { learningPathItemId: itemId } : undefined);
        return;
      }
    } catch (e) {}
    try {
      var inp = document.getElementById('input');
      if (inp) {
        inp.value = t;
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        var sb = document.getElementById('sendBtn');
        if (sb && !sb.disabled) sb.click();
      }
    } catch (e) {}
  }
  function prefill(text) {
    var inp = document.getElementById('input');
    if (!inp) return;
    inp.value = clean(text, 400);
    try { inp.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    try { if (typeof window.autosize === 'function') window.autosize(); } catch (e) {}
    try { inp.focus({ preventScroll: true }); } catch (e) {}
  }
  function openSession(sid, messageId) {
    if (!sid) return;
    try {
      if (typeof window.openHistorySession === 'function') {
        window.openHistorySession(sid, messageId ? { highlightMessageId: messageId } : undefined);
        return;
      }
    } catch (e) {}
  }
  function openReview() {
    try { if (typeof window.openReviewOverlay === 'function') { window.openReviewOverlay('review'); return; } } catch (e) {}
    try { var b = document.getElementById('reviewOpenBtn'); if (b) b.click(); } catch (e) {}
  }
  function statusLabel(status) {
    if (status === 'mastered') return 'Solid';
    if (status === 'needs_review') return 'Needs a refresh';
    if (status === 'covered' || status === 'in_progress') return 'Learning';
    return 'Up next';
  }
  function statusClass(status) {
    if (status === 'mastered') return 'is-solid';
    if (status === 'needs_review') return 'is-refresh';
    if (status === 'covered' || status === 'in_progress') return 'is-learning';
    return 'is-next';
  }
  function normPath(raw) {
    if (!raw) return null;
    try { if (typeof window.normalizeLearningPath === 'function') return window.normalizeLearningPath(raw); } catch (e) {}
    try { if (window.ZivoLearning && typeof window.ZivoLearning.normalizePath === 'function') return window.ZivoLearning.normalizePath(raw); } catch (e) {}
    return raw && raw.items ? raw : null;
  }
  function pathCounts(lp) {
    var items = (lp && Array.isArray(lp.items)) ? lp.items : [];
    var c = { total: items.length, solid: 0, learning: 0, refresh: 0, up_next: 0 };
    items.forEach(function (it) {
      var st = String((it && it.status) || 'todo');
      if (st === 'mastered') c.solid += 1;
      else if (st === 'needs_review') c.refresh += 1;
      else if (st === 'covered' || st === 'in_progress') c.learning += 1;
      else c.up_next += 1;
    });
    return c;
  }
  function summaryText(c) {
    var bits = [];
    if (c.solid) bits.push(c.solid + ' solid');
    if (c.learning) bits.push(c.learning + ' learning');
    if (c.refresh) bits.push(c.refresh + ' to refresh');
    if (c.up_next) bits.push(c.up_next + ' up next');
    return bits.join(' · ') || c.total + ' stops';
  }
  function currentItem(lp) {
    var items = (lp && Array.isArray(lp.items)) ? lp.items : [];
    var curId = lp && lp.current_id ? String(lp.current_id) : '';
    var cur = null;
    if (curId) cur = items.find(function (it) { return String(it.id) === curId; }) || null;
    if (!cur) cur = items.find(function (it) { return it.status === 'needs_review'; }) || null;
    if (!cur) cur = items.find(function (it) { return it.status === 'in_progress' || it.status === 'covered'; }) || null;
    if (!cur) cur = items.find(function (it) { return it.status !== 'mastered'; }) || null;
    if (!cur && items.length) cur = items[items.length - 1];
    return cur;
  }

  /* ---------- Modal shell ---------- */
  function closeModal() {
    if (modal && modal.overlay && modal.overlay.parentNode) modal.overlay.parentNode.removeChild(modal.overlay);
    if (modal && modal.prevFocus && typeof modal.prevFocus.focus === 'function') { try { modal.prevFocus.focus({ preventScroll: true }); } catch (e) {} }
    modal = null;
  }
  function openModal(opts) {
    closeModal();
    opts = opts || {};
    var overlay = el('div', 'cp-overlay');
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', opts.title || 'Zivo companion');
    var sheet = el('div', 'cp-sheet');
    var head = el('div', 'cp-sheet-head');
    var headMain = el('div');
    if (opts.kicker) headMain.appendChild(el('div', 'cp-kicker', opts.kicker));
    headMain.appendChild(el('h2', 'cp-sheet-title', opts.title || ''));
    if (opts.sub) headMain.appendChild(el('p', 'cp-sheet-sub', opts.sub));
    var close = btn('×', 'cp-sheet-close', closeModal, { 'aria-label': 'Close' });
    head.append(headMain, close);
    var body = el('div', 'cp-sheet-body');
    sheet.append(head, body);
    overlay.appendChild(sheet);
    overlay.addEventListener('click', function (ev) { if (ev.target === overlay) closeModal(); });
    overlay.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') closeModal(); });
    document.body.appendChild(overlay);
    modal = { overlay: overlay, sheet: sheet, body: body, prevFocus: document.activeElement, close: closeModal, rerender: null };
    try { close.focus({ preventScroll: true }); } catch (e) {}
    return modal;
  }

  /* ---------- Our path sheet ---------- */
  function pathAction(action, payload, sid) {
    sid = sid || activeSid || currentSid();
    if (!sid) return Promise.resolve(null);
    return fetch('/api/sessions/' + encodeURIComponent(sid) + '/learning_path', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({ action: action }, payload || {}))
    }).then(safeJson).then(function (d) {
      if (!d || d.ok === false) { try { if (window.toast) toast((d && d.error) || 'Could not update Our path.'); } catch (e) {} return null; }
      activePath = normPath(d.learning_path || activePath);
      if (Array.isArray(d.learning_paths_archive)) activeArchive = d.learning_paths_archive;
      renderPathBar();
      try {
        if (typeof window.updateActiveLearningPath === 'function' && activePath) {
          window.updateActiveLearningPath(d.learning_path || activePath, activeArchive, { sid: sid, followups: d.followups, followupItems: d.followup_items });
        }
      } catch (e) {}
      fetchSnapshot();
      return d;
    }).catch(function () { return null; });
  }

  function buildPathBody(host, lp, archive, sid) {
    host.textContent = '';
    if (!lp) {
      host.appendChild(el('p', 'cp-note', 'No active path yet. Ask Zivo to teach you a topic and your path will appear here.'));
      return;
    }
    var items = Array.isArray(lp.items) ? lp.items.slice() : [];
    var counts = pathCounts(lp);
    host.appendChild(el('p', 'cp-note', summaryText(counts)));
    var cur = currentItem(lp);
    if (cur) {
      var nowSec = el('div', 'cp-section');
      nowSec.appendChild(el('div', 'cp-section-label', 'Now'));
      var now = el('div', 'cp-now');
      var nowTitle = el('div', 'cp-now-title', cur.title || 'Current step');
      var nowBadge = el('span', 'cp-status ' + statusClass(cur.status), statusLabel(cur.status));
      nowTitle.appendChild(nowBadge);
      now.appendChild(nowTitle);
      if (cur.prompt) now.appendChild(el('p', 'cp-now-prompt', cur.prompt));
      var nowActs = el('div', 'cp-actions');
      var prompt = cur.status === 'covered'
        ? ('Quiz me on ' + cur.title + ' to make sure I really know it.')
        : (cur.status === 'needs_review'
          ? ('Let us revisit ' + cur.title + ' with a fresh example and check it again.')
          : (cur.prompt || ('Teach me ' + cur.title + '.')));
      nowActs.appendChild(btn((cur.status === 'mastered' ? 'Revisit' : 'Continue this'), 'cp-btn is-primary is-small', function () {
        closeModal(); ask(prompt, cur.id);
      }));
      now.appendChild(nowActs);
      nowSec.appendChild(now);
      host.appendChild(nowSec);
    }
    var upcoming = items.filter(function (it) { return it.status !== 'mastered' && (!cur || String(it.id) !== String(cur.id)); });
    var solid = items.filter(function (it) { return it.status === 'mastered'; });
    function appendRows(container, rows, solidMode) {
      rows.forEach(function (it) {
        var row = el('div', 'cp-row');
        var main = el('button', 'cp-row-main', function () {
          closeModal();
          var p = solidMode ? ('Quiz me on ' + it.title + ' to make sure I still know it.')
            : (it.status === 'covered' ? ('Quiz me on ' + it.title + ' to make sure I really know it.')
              : (it.status === 'needs_review' ? ('Let us revisit ' + it.title + ' with a fresh example and check it again.')
                : (it.prompt || ('Teach me ' + it.title + '.'))));
          ask(p, it.id);
        });
        main.type = 'button';
        var titleLine = el('span', 'cp-row-title', it.title || it.id || 'Step');
        titleLine.appendChild(el('span', 'cp-status ' + statusClass(it.status), statusLabel(it.status)));
        main.appendChild(titleLine);
        main.appendChild(el('span', 'cp-row-sub', it.prompt || statusLabel(it.status)));
        row.appendChild(main);
        var mark = btn(solidMode ? 'Revisit' : 'Mark solid', 'cp-btn is-small is-quiet', function () {
          mark.disabled = true;
          pathAction(solidMode ? 'set_status' : 'set_status', {
            item_id: it.id, status: solidMode ? 'needs_review' : 'mastered'
          }, sid).then(function () {
            buildPathBody(host, activePath, activeArchive, sid);
          });
        });
        row.appendChild(mark);
        container.appendChild(row);
      });
    }
    if (upcoming.length) {
      var nextSec = el('div', 'cp-section');
      nextSec.appendChild(el('div', 'cp-section-label', 'Up next (' + upcoming.length + ')'));
      var list = el('div');
      appendRows(list, upcoming.slice(0, pathShowAll ? upcoming.length : 3), false);
      nextSec.appendChild(list);
      if (upcoming.length > 3) {
        var more = btn(pathShowAll ? 'Show fewer' : ('Show ' + (upcoming.length - 3) + ' more'), 'cp-btn is-small is-quiet', function () {
          pathShowAll = !pathShowAll;
          buildPathBody(host, activePath || lp, activeArchive, sid);
        });
        nextSec.appendChild(more);
      }
      host.appendChild(nextSec);
    }
    if (solid.length) {
      var solidSec = el('div', 'cp-section');
      var details = document.createElement('details');
      details.appendChild(el('summary', 'cp-section-label', 'Solid (' + solid.length + ')'));
      var slist = el('div');
      appendRows(slist, solid, true);
      details.appendChild(slist);
      solidSec.appendChild(details);
      host.appendChild(solidSec);
    }
    var addSec = el('div', 'cp-section');
    addSec.appendChild(el('div', 'cp-section-label', 'Add a stop'));
    var form = el('form', 'cp-add-row');
    var inp = el('input', 'cp-input');
    inp.type = 'text'; inp.maxLength = 68; inp.placeholder = 'What else do you want to learn?';
    inp.setAttribute('aria-label', 'Add a stop to Our path');
    var addBtn = btn('Add', 'cp-btn is-primary is-small', null);
    addBtn.type = 'submit';
    form.append(inp, addBtn);
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var val = clean(inp.value, 68);
      if (val.length < 2) { inp.focus(); return; }
      addBtn.disabled = true;
      pathAction('add_item', { title: val }, sid).then(function (d) {
        addBtn.disabled = false;
        if (d) { inp.value = ''; buildPathBody(host, activePath, activeArchive, sid); }
      });
    });
    addSec.appendChild(form);
    host.appendChild(addSec);
    var manageSec = el('div', 'cp-section');
    var mdet = document.createElement('details');
    mdet.appendChild(el('summary', 'cp-section-label', 'Manage path'));
    var mrow = el('div', 'cp-actions');
    var resetArmed = false;
    var resetBtn = btn('Reset progress', 'cp-btn is-small', function () {
      if (!resetArmed) { resetArmed = true; resetBtn.textContent = 'Click again to reset'; return; }
      resetBtn.disabled = true;
      pathAction('reset', {}, sid).then(function (d) { if (d) buildPathBody(host, activePath, activeArchive, sid); });
      resetArmed = false;
    });
    mrow.appendChild(resetBtn);
    if (Array.isArray(archive) && archive.length) {
      archive.forEach(function (prev) {
        if (!prev || !prev.topic) return;
        mrow.appendChild(btn('Restore ' + prev.topic, 'cp-btn is-small', function () {
          pathAction('restore', { topic: prev.topic }, sid).then(function (d) { if (d) buildPathBody(host, activePath, activeArchive, sid); });
        }));
      });
    }
    mdet.appendChild(mrow);
    manageSec.appendChild(mdet);
    host.appendChild(manageSec);
  }
  function openPath(pathObj, archive, sid, loaded) {
    sid = sid || activeSid || currentSid();
    var start = pathObj || (loaded ? null : activePath);
    if (!start && sid && !loaded) {
      fetch('/api/companion/path?session_id=' + encodeURIComponent(sid), { credentials: 'same-origin', cache: 'no-store' })
        .then(safeJson).then(function (d) {
          if (d && d.ok) {
            activeSid = sid;
            setPath(d.learning_path || null, Array.isArray(d.learning_paths_archive) ? d.learning_paths_archive : [], { sid: sid });
            openPath(activePath, activeArchive, sid, true);
          } else openPath(null, [], sid, true);
        }).catch(function () { openPath(null, [], sid, true); });
      return;
    }
    var lp = normPath(start);
    pathShowAll = false;
    var ctx = openModal({
      kicker: lp ? 'Our path' : 'Learning path',
      title: lp ? (lp.topic || 'Our path') : 'Our path',
      sub: lp ? summaryText(pathCounts(lp)) : '',
      body: null
    });
    function rerender() {
      ctx.rerender = function () { buildPathBody(ctx.body, activePath || lp, activeArchive, sid); };
      buildPathBody(ctx.body, lp, archive || activeArchive, sid);
    }
    // Keep activePath synced with sheet source when opened from history.
    if (sid && (!activeSid || activeSid !== sid) && lp) { activeSid = sid; activePath = lp; activeArchive = archive || activeArchive; renderPathBar(); }
    rerender();
  }

  /* ---------- Persistent path bar ---------- */
  function ensurePathBar() {
    var wrap = document.querySelector('.composer-wrap');
    if (!wrap) return null;
    var bar = document.getElementById('cpPathBar');
    if (!bar) {
      bar = el('div', 'cp-path-bar');
      bar.id = 'cpPathBar';
      bar.hidden = true;
      bar.setAttribute('role', 'region');
      bar.setAttribute('aria-label', 'Our path');
      var composer = wrap.querySelector('.composer');
      if (composer) wrap.insertBefore(bar, composer);
      else wrap.appendChild(bar);
    }
    return bar;
  }
  function renderPathBar() {
    var bar = ensurePathBar();
    if (!bar) return;
    var lp = normPath(activePath);
    if (!lp || !Array.isArray(lp.items) || lp.items.length < 2) { bar.hidden = true; bar.textContent = ''; return; }
    bar.textContent = '';
    bar.hidden = false;
    var c = pathCounts(lp);
    var cur = currentItem(lp);
    bar.appendChild(el('span', 'cp-path-topic', lp.topic || 'Our path'));
    bar.appendChild(el('span', 'cp-path-next', cur && cur.title ? ('Now: ' + cur.title) : summaryText(c)));
    bar.appendChild(el('span', 'cp-path-count', (c.solid + c.learning) + '/' + c.total + ' explored'));
    bar.appendChild(btn('Our path', 'cp-btn is-small cp-path-open', function () {
      openPath(lp, activeArchive, activeSid || currentSid());
    }, { 'aria-label': 'Open Our path' }));
  }
  function setPath(rawPath, rawArchive, opts) {
    opts = opts || {};
    activePath = normPath(rawPath || null);
    if (Array.isArray(rawArchive)) activeArchive = rawArchive;
    if (opts.sid) activeSid = String(opts.sid);
    renderPathBar();
    if (modal && modal.rerender && modal.overlay && modal.overlay.classList.contains('cp-overlay')) {
      // If Our path sheet is open for this session, refresh it in place.
      try { if (opts.sid && opts.sid !== modal.sid) {} } catch (e) {}
    }
  }

  /* ---------- Welcome / Today companion card ---------- */
  function mountWelcome() {
    var welcome = document.getElementById('welcome');
    if (!welcome) return;
    var old = welcome.querySelector('.cp-welcome-card');
    if (old) old.remove();
    if (!snap || snap.empty || !snap.enabled) return;
    var card = el('div', 'cp-welcome-card');
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', snap.greeting ? (snap.greeting + (snap.name ? ', ' + snap.name : '')) : 'Welcome back');
    var greet = snap.greeting ? (snap.greeting + (snap.name ? ', ' + snap.name : '')) : 'Welcome back';
    card.appendChild(el('div', 'cp-kicker', greet));
    var ls = snap.last_session || {};
    if (ls.session_id || ls.topic) {
      var line = el('div', 'cp-welcome-line');
      var topic = ls.topic || ls.title || 'your last topic';
      var next = (snap.next_step && snap.next_step.title) || ls.next_title || '';
      line.textContent = 'Last time: ' + topic + (next ? ' · Next: ' + next : '');
      card.appendChild(line);
      var bits = [];
      if (ls.can_now) bits.push(ls.can_now);
      if (ls.still_shaky && !/nothing flagged/i.test(ls.still_shaky)) bits.push(ls.still_shaky);
      if (bits.length) card.appendChild(el('p', 'cp-welcome-sub', bits.join(' ')));
    }
    if (snap.last_proof && snap.last_proof.quote) {
      var echo = el('blockquote', 'cp-welcome-echo', '“' + snap.last_proof.quote + '”');
      echo.appendChild(el('small', '', 'In your words' + (snap.last_proof.topic ? ' · ' + snap.last_proof.topic : '') + (snap.last_proof.date ? ' · ' + snap.last_proof.date : '')));
      card.appendChild(echo);
    }
    var acts = el('div', 'cp-actions');
    if (ls.session_id) {
      acts.appendChild(btn('Pick it up', 'cp-btn is-primary', function () { openSession(ls.session_id); }));
    } else if (snap.next_step && snap.next_step.prompt) {
      acts.appendChild(btn('Pick it up', 'cp-btn is-primary', function () { prefill(snap.next_step.prompt); }));
    }
    var due = Number((snap.due || {}).now || 0);
    if (due > 0) {
      acts.appendChild(btn('Review ' + due + ' due', 'cp-btn', function () { openReview(); }));
    }
    if (ls.session_id && ls.next_prompt && !ls.next_title && due === 0) {
      acts.appendChild(btn('Just 2 minutes', 'cp-btn', function () { prefill(ls.next_prompt); }));
    } else if (due > 0) {
      acts.appendChild(btn('Just 2 minutes', 'cp-btn', function () { openReview(); }));
    }
    acts.appendChild(btn('What I remember', 'cp-btn is-quiet', openNotes));
    if (ls.session_id || snap.last_proof) {
      acts.appendChild(btn('Start fresh', 'cp-btn is-quiet', function () {
        var c = document.getElementById('cpWelcomeCard');
        if (card && card.parentNode) card.remove();
        var inp = document.getElementById('input');
        if (inp) try { inp.focus({ preventScroll: true }); } catch (e) {}
      }));
    }
    card.appendChild(acts);
    if (!snap.checkin || !snap.checkin.done) {
      if (!snap.empty || ls.session_id) card.appendChild(buildCheckinBlock());
    } else if (snap.checkin.done) {
      var ch = el('div', 'cp-checkin');
      var label = (snap.checkin.minutes ? snap.checkin.minutes + ' min' : 'A short session') + (snap.checkin.energy ? ' · ' + energyLabel(snap.checkin.energy) : '');
      ch.appendChild(el('span', 'cp-chip-label', 'Today’s pace: ' + label));
      card.appendChild(ch);
    }
    if (snap.callback) card.appendChild(buildCallbackBlock());
    var suggestions = welcome.querySelector('.welcome-suggestions');
    if (suggestions && suggestions.parentNode === welcome) welcome.insertBefore(card, suggestions);
    else welcome.appendChild(card);
    try { card.id = 'cpWelcomeCard'; } catch (e) {}
  }
  function energyLabel(e) {
    if (e === 'fumes') return 'Gentle';
    if (e === 'sharp') return 'Push';
    return 'Steady';
  }
  function buildCheckinBlock() {
    var block = el('div', 'cp-checkin');
    block.appendChild(el('span', 'cp-chip-label', 'How is today shaping up?'));
    var row = el('div', 'cp-chip-row');
    ['fumes', 'steady', 'sharp'].forEach(function (energy) {
      var b = btn(energyLabel(energy), 'cp-chip' + (checkinDraft.energy === energy ? ' is-chosen' : ''), function () {
        submitCheckin(energy, checkinDraft.minutes || 10);
      }, { 'aria-pressed': checkinDraft.energy === energy ? 'true' : 'false' });
      row.appendChild(b);
    });
    row.appendChild(el('span', 'cp-chip-label', '·'));
    [[2, '2 min'], [10, '10 min'], [25, '25 min']].forEach(function (pair) {
      row.appendChild(btn(pair[1], 'cp-chip' + (checkinDraft.minutes === pair[0] ? ' is-chosen' : ''), function () {
        submitCheckin(checkinDraft.energy || 'steady', pair[0]);
      }, { 'aria-pressed': checkinDraft.minutes === pair[0] ? 'true' : 'false' }));
    });
    block.appendChild(row);
    return block;
  }
  function submitCheckin(energy, minutes) {
    checkinDraft.energy = energy;
    checkinDraft.minutes = minutes;
    api('checkin', { energy: energy, minutes: minutes, session_id: currentSid() }).then(function (d) {
      if (d && d.companion) { snap = d.companion; mountWelcome(); mountToday(); }
    });
  }
  function buildCallbackBlock() {
    var cb = snap.callback;
    var block = el('div', 'cp-callback');
    var text = el('span', 'cp-callback-text', cb.text || 'One gentle next step is ready.');
    block.appendChild(text);
    var acts = el('div', 'cp-actions');
    acts.appendChild(btn('Try it', 'cp-btn is-small is-primary', function () { actOnCallback(cb, true); }));
    acts.appendChild(btn('Not today', 'cp-btn is-small is-quiet', function () { actOnCallback(cb, false); }));
    block.appendChild(acts);
    if (cb.key && !shownNudges[cb.key]) {
      shownNudges[cb.key] = true;
      api('nudge_seen', { key: cb.key });
    }
    return block;
  }
  function actOnCallback(cb, accepted) {
    if (!accepted) {
      if (cb.kind === 'callback' && cb.id) api('callback_action', { id: cb.id, op: 'dismiss' });
      else api('event', { kind: 'nudge_dismissed', ref: cb.key || cb.kind || '' });
      api('nudge_seen', { key: cb.key || '' });
      fetchSnapshot().then(function () { mountWelcome(); mountToday(); });
      return;
    }
    if (cb.kind === 'callback' && cb.id) api('callback_action', { id: cb.id, op: 'done' });
    else if (cb.key) api('nudge_seen', { key: cb.key });
    api('event', { kind: 'nudge_acted', ref: cb.key || cb.kind || '' });
    if (cb.kind === 'review') { openReview(); return; }
    if (cb.prompt) { ask(cb.prompt, cb.item_id || ''); return; }
    if (cb.session_id) { openSession(cb.session_id); return; }
    openReview();
  }

  /* ---------- Our notes / What I remember ---------- */
  function openNotes() {
    var ctx = openModal({ kicker: 'Your companion', title: 'What I remember', sub: 'Everything here is yours to revisit or forget.', body: null });
    function render() {
      ctx.body.textContent = '';
      fetchSnapshot().then(function (d) {
        var notes = (d.our_notes && typeof d.our_notes === 'object') ? d.our_notes : {};
        if (!modal || modal !== ctx) return;
        var any = false;
        var nextTime = notes.next_time || (d.last_session && d.last_session.next_time) || '';
        if (nextTime) {
          any = true;
          var sec = el('div', 'cp-section');
          sec.appendChild(el('div', 'cp-section-label', 'Next time'));
          sec.appendChild(el('p', 'cp-note', nextTime));
          ctx.body.appendChild(sec);
        }
        var proofs = Array.isArray(notes.proofs) ? notes.proofs : [];
        if (proofs.length) {
          any = true;
          var psec = el('div', 'cp-section');
          psec.appendChild(el('div', 'cp-section-label', 'In your words'));
          proofs.forEach(function (p) {
            if (!p || !p.quote) return;
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            var q = el('blockquote', 'cp-quote', '“' + p.quote + '”');
            q.appendChild(el('small', '', (p.topic || 'Idea') + (p.date ? ' · ' + p.date : '')));
            main.appendChild(q);
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Practice', 'cp-btn is-small', function () { closeModal(); ask('Quiz me on ' + (p.topic || 'that idea') + ' with one fresh question.'); }));
            acts.appendChild(btn('Forget', 'cp-btn is-small is-quiet', function () {
              api('forget', { kind: 'proof', id: p.id || p.quote }).then(render);
            }));
            row.append(main, acts); psec.appendChild(row);
          });
          if (psec.children.length > 1) ctx.body.appendChild(psec);
        }
        var shaky = Array.isArray(notes.shaky) ? notes.shaky : [];
        var assess = Array.isArray(notes.self_assessments) ? notes.self_assessments : [];
        if (shaky.length || assess.length) {
          any = true;
          var ssec = el('div', 'cp-section');
          ssec.appendChild(el('div', 'cp-section-label', 'Still cooking'));
          shaky.forEach(function (m) {
            if (!m) return;
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            main.appendChild(el('div', 'cp-row-title', m.wrong || m.topic || 'A wobbly idea'));
            if (m.right) main.appendChild(el('p', 'cp-note', m.right));
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Practice', 'cp-btn is-small', function () { closeModal(); ask('Let us revisit ' + (m.topic || m.wrong || 'this idea') + ' with a fresh example.'); }));
            acts.appendChild(btn('Forget', 'cp-btn is-small is-quiet', function () { api('forget', { kind: 'shaky', id: m.id || m.wrong }).then(render); }));
            row.append(main, acts); ssec.appendChild(row);
          });
          assess.slice().reverse().forEach(function (a) {
            if (!a || (a.status !== 'not_yet' && a.status !== 'unsure')) return;
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            main.appendChild(el('div', 'cp-row-title', a.title || a.topic || 'Still wobbly'));
            main.appendChild(el('p', 'cp-note', a.status === 'not_yet' ? 'You marked this as not yet solid.' : 'You were not sure yet.'));
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Practice', 'cp-btn is-small', function () { closeModal(); ask('Let us revisit ' + (a.title || a.topic || 'this idea') + ' with a fresh example.'); }));
            row.append(main, acts); ssec.appendChild(row);
          });
          if (ssec.children.length > 1) ctx.body.appendChild(ssec);
        }
        var phrases = Array.isArray(notes.phrases) ? notes.phrases : [];
        if (phrases.length) {
          any = true;
          var phsec = el('div', 'cp-section');
          phsec.appendChild(el('div', 'cp-section-label', 'Phrases to reuse'));
          phrases.slice(0, 8).forEach(function (p) {
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            main.appendChild(el('div', 'cp-row-title', p));
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Practice', 'cp-btn is-small', function () { closeModal(); ask('Give me one example sentence using this phrase: ' + p); }));
            acts.appendChild(btn('Forget', 'cp-btn is-small is-quiet', function () { api('forget', { kind: 'phrase', id: p }).then(render); }));
            row.append(main, acts); phsec.appendChild(row);
          });
          ctx.body.appendChild(phsec);
        }
        var parked = Array.isArray(notes.parked) ? notes.parked : [];
        if (parked.length) {
          any = true;
          var lsec = el('div', 'cp-section');
          lsec.appendChild(el('div', 'cp-section-label', 'For later'));
          parked.forEach(function (item) {
            if (!item || !item.question) return;
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            main.appendChild(el('div', 'cp-row-title', item.question));
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Pick it up', 'cp-btn is-small', function () { closeModal(); ask(item.question); }));
            acts.appendChild(btn('Let it go', 'cp-btn is-small is-quiet', function () { api('park_action', { id: item.id, op: 'dismiss' }).then(render); }));
            row.append(main, acts); lsec.appendChild(row);
          });
          ctx.body.appendChild(lsec);
        }
        var memories = Array.isArray(notes.memories) ? notes.memories : [];
        if (memories.length) {
          any = true;
          var msec = el('div', 'cp-section');
          msec.appendChild(el('div', 'cp-section-label', 'What Zivo remembers'));
          memories.forEach(function (m) {
            if (!m || !m.text) return;
            var row = el('div', 'cp-notes-item');
            var main = el('div', 'cp-notes-item-main');
            main.appendChild(el('div', 'cp-row-title', m.text));
            main.appendChild(el('p', 'cp-note', m.kind || 'note'));
            var acts = el('div', 'cp-notes-actions');
            acts.appendChild(btn('Forget', 'cp-btn is-small is-quiet', function () {
              fetch('/api/memories/' + encodeURIComponent(m.id), { method: 'DELETE', credentials: 'same-origin' })
                .then(safeJson).then(render).catch(function () { render(); });
            }));
            row.append(main, acts); msec.appendChild(row);
          });
          ctx.body.appendChild(msec);
        }
        var rememberSec = el('div', 'cp-section');
        rememberSec.appendChild(el('div', 'cp-section-label', 'Remember something for me'));
        var form = el('form', 'cp-add-row');
        var inp = el('input', 'cp-input');
        inp.type = 'text'; inp.placeholder = 'For example: I am in Class 10, exam in March'; inp.maxLength = 200;
        inp.setAttribute('aria-label', 'Remember a fact for later');
        var save = btn('Save', 'cp-btn is-primary is-small', null); save.type = 'submit';
        form.append(inp, save);
        form.addEventListener('submit', function (ev) {
          ev.preventDefault();
          var val = clean(inp.value, 200);
          if (!val) { inp.focus(); return; }
          save.disabled = true;
          api('remember', { text: val, kind: 'note' }).then(function () { save.disabled = false; inp.value = ''; render(); });
        });
        rememberSec.appendChild(form);
        ctx.body.appendChild(rememberSec);
        if (!any) ctx.body.insertBefore(el('p', 'cp-empty-note', 'Nothing saved yet. As you learn, your own words and next steps will collect here.'), rememberSec);
      });
    }
    render();
  }

  /* ---------- Today companion hero ---------- */
  function mountToday() {
    if (!document.body || document.body.dataset.page !== 'today') return;
    var host = document.getElementById('pageToday');
    if (!host || host.hidden) return;
    var old = host.querySelector('.cp-today-card');
    if (old) old.remove();
    if (!snap || !snap.enabled) return;
    var card = el('div', 'cp-today-card');
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', 'Continue learning');
    var greet = (snap.greeting || 'Welcome') + (snap.name ? ', ' + snap.name : '');
    card.appendChild(el('div', 'cp-kicker', greet));
    var ls = snap.last_session || {};
    var line = el('div', 'cp-welcome-line');
    if (ls.session_id) {
      var topic = ls.topic || ls.title || 'your last topic';
      var next = (snap.next_step && snap.next_step.title) || ls.next_title || '';
      line.textContent = 'Pick up where you left off' + (topic ? ': ' + topic : '') + (next ? ' · Next: ' + next : '');
    } else {
      line.textContent = 'What would you like to understand first?';
    }
    card.appendChild(line);
    if (ls.can_now) card.appendChild(el('p', 'cp-welcome-sub', ls.can_now));
    if (snap.last_proof && snap.last_proof.quote) {
      var echo = el('blockquote', 'cp-welcome-echo', '“' + snap.last_proof.quote + '”');
      echo.appendChild(el('small', '', 'In your words' + (snap.last_proof.topic ? ' · ' + snap.last_proof.topic : '')));
      card.appendChild(echo);
    }
    var acts = el('div', 'cp-actions');
    if (ls.session_id) {
      acts.appendChild(btn('Continue learning', 'cp-btn is-primary', function () { openSession(ls.session_id); }));
    } else if (snap.next_step && snap.next_step.prompt) {
      acts.appendChild(btn('Continue learning', 'cp-btn is-primary', function () { prefill(snap.next_step.prompt); }));
    }
    var due = Number((snap.due || {}).now || 0);
    if (due > 0) acts.appendChild(btn('Refresh ' + due + ' idea' + (due === 1 ? '' : 's') + ' · 2 min', 'cp-btn', function () { openReview(); }));
    if (ls.session_id && ls.path && Number(ls.path.total || 0) >= 2) {
      acts.appendChild(btn('Our path', 'cp-btn', function () { openPath(null, [], ls.session_id); }, { 'aria-label': 'Open Our path for your last lesson' }));
    }
    acts.appendChild(btn('What I remember', 'cp-btn is-quiet', openNotes));
    card.appendChild(acts);
    if (!snap.checkin || !snap.checkin.done) card.appendChild(buildCheckinBlock());
    else if (snap.checkin.done) {
      var ch = el('div', 'cp-checkin');
      ch.appendChild(el('span', 'cp-chip-label', 'Today’s pace: ' + (snap.checkin.minutes ? snap.checkin.minutes + ' min' : 'A short session') + (snap.checkin.energy ? ' · ' + energyLabel(snap.checkin.energy) : '')));
      card.appendChild(ch);
    }
    if (snap.callback) card.appendChild(buildCallbackBlock());
    var header = host.querySelector('.page-head');
    if (header && header.nextSibling) host.insertBefore(card, header.nextSibling);
    else host.insertBefore(card, host.firstChild);
  }

  /* ---------- Proof / In your words closing note ---------- */
  function onProof(proof, ctx, row) {
    var q = proof && typeof proof.quote === 'string' ? proof.quote : '';
    if (!q || !row) return;
    var lessonWrap = row.querySelector('[data-zl-lesson-wrap]');
    if (!lessonWrap) return;
    var closing = lessonWrap.querySelector('[data-zl-closing]');
    if (!closing) {
      closing = el('div', 'zl-closing');
      closing.setAttribute('data-zl-closing', '');
      var card = lessonWrap.querySelector('.zl-lesson') || lessonWrap;
      var foot = card.querySelector('.zl-know-footer');
      if (foot && foot.parentNode) foot.parentNode.insertBefore(closing, foot.nextSibling);
      else card.appendChild(closing);
    }
    closing.textContent = '';
    closing.appendChild(el('div', 'zl-closing-label', 'In your words'));
    var quote = el('blockquote', 'zl-in-your-words', '“' + clean(q, 180) + '”');
    quote.setAttribute('aria-label', 'Your explanation, saved to proofs');
    closing.appendChild(quote);
    closing.appendChild(el('div', 'zl-in-your-words-rule'));
    var date = clean(proof.date || '', 20);
    closing.appendChild(el('span', 'zl-proof-stamp', 'Proved' + (date ? ' · ' + date : '')));
    try { fetchSnapshot(); } catch (e) {}
  }
  function tomorrowIso() {
    var d = new Date();
    d.setDate(d.getDate() + 1);
    var m = String(d.getMonth() + 1).padStart(2, '0');
    var day = String(d.getDate()).padStart(2, '0');
    return d.getFullYear() + '-' + m + '-' + day;
  }
  function keepWarm(payload) {
    var p = payload || {};
    var topic = clean(p.topic || p.title || 'this idea', 100);
    var title = clean(p.title || p.topic || 'this idea', 100);
    var id = 'cb-' + topic.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40);
    return api('callback', {
      id: id,
      topic: topic,
      title: title,
      prompt: clean(p.prompt || ('Quiz me on ' + title + ' with one fresh question.'), 220),
      item_id: p.item_id || '',
      session_id: p.session_id || currentSid(),
      due_day: p.due_day || tomorrowIso()
    }).then(function (d) {
      if (d && d.companion) snap = d.companion;
      return d;
    });
  }
  function selfAssess(payload) {
    var p = payload || {};
    if (!p.topic && p.title) p.topic = p.title;
    return api('self_assess', p).then(function (d) {
      if (d && d.companion) snap = d.companion;
      try { mountWelcome(); mountToday(); } catch (e) {}
      return d;
    });
  }

  /* ---------- Boot / refresh ---------- */
  function refresh() {
    return fetchSnapshot().then(function (d) {
      if (!d || !d.ok) return d;
      try { mountWelcome(); } catch (e) {}
      try { mountToday(); } catch (e) {}
      return d;
    });
  }
  function onNewChat() {
    activePath = null; activeArchive = []; activeSid = '';
    renderPathBar();
    refresh();
  }
  function afterPathResponse(rawPath, rawArchive, sid) {
    setPath(rawPath, rawArchive, { sid: sid });
    refresh();
  }
  function boot() {
    try {
      if (typeof activeLearningPath !== 'undefined' && activeLearningPath) {
        setPath(activeLearningPath, activeLearningPathsArchive, { sid: (typeof sessionId === 'string' ? sessionId : '') });
      }
    } catch (e) {}
    try { refresh(); } catch (e) {}
    try {
      if (todayTimer) clearInterval(todayTimer);
      todayTimer = setInterval(mountToday, 900);
    } catch (e) {}
    try {
      document.addEventListener('zivo-learning-reply', function () { fetchSnapshot().then(function () { mountWelcome(); mountToday(); }); });
    } catch (e) {}
  }
  CP.refresh = refresh;
  CP.setPath = setPath;
  CP.openPath = openPath;
  CP.openNotes = openNotes;
  CP.onNewChat = onNewChat;
  CP.onProof = onProof;
  CP.keepWarm = keepWarm;
  CP.selfAssess = selfAssess;
  CP.afterPathResponse = afterPathResponse;
  CP.snapshot = function () { return snap; };
  CP.openReview = openReview;
  CP.openSession = openSession;
  CP.prefill = prefill;
  CP.ask = ask;
  CP._pathAction = pathAction;
  CP._closeModal = closeModal;
  CP._mountToday = mountToday;
  window.ZivoCompanion = CP;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
