/* Zivo Workstream A ledger UI: calibration/forecast card, exam-miss review button
   and typed review cards. Defensive and self-contained; no inline HTML strings. */
(function () {
  'use strict';
  if (window.__zflLedgerLoaded) return;
  window.__zflLedgerLoaded = true;

  var TYPED_KINDS = { cloze: 1, shortanswer: 1, worked: 1, codereview: 1, oral: 1, mnemonic: 1 };
  var insightsCache = { data: null, at: 0, pending: null, waiters: [] };
  var examMissState = {};
  var observerScheduled = false;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeGet(fn) {
    try { return fn(); } catch (e) { return null; }
  }

  function injectStyle() {
    if (document.getElementById('zfl-style')) return;
    var css = [
      '.zfl-insights{border:1px solid var(--line,#d8d6ce);border-radius:12px;background:var(--surface,#fff);padding:12px 14px;margin:10px 0;color:#1b2232;font-size:12.5px;line-height:1.45}',
      'html[data-theme="dark"] .zfl-insights{background:#11141c;border-color:rgba(255,255,255,.12);color:#e8edf7}',
      '.zfl-insights-title{font-size:12px;font-weight:800;letter-spacing:.02em;text-transform:uppercase;color:#4c5769;margin:0 0 7px}',
      'html[data-theme="dark"] .zfl-insights-title{color:#9aa6ba}',
      '.zfl-cal-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}',
      '.zfl-cal-cell{border:1px solid var(--line,#d8d6ce);border-radius:8px;padding:7px 9px;background:#faf9f6}',
      'html[data-theme="dark"] .zfl-cal-cell{background:#191c25;border-color:rgba(255,255,255,.1)}',
      '.zfl-cal-label{display:block;font-size:10.5px;font-weight:700;color:#5b6679;text-transform:uppercase;letter-spacing:.03em}',
      'html[data-theme="dark"] .zfl-cal-label{color:#9aa6ba}',
      '.zfl-cal-value{display:block;font-size:17px;font-weight:800;color:#1b2232;margin-top:2px}',
      'html[data-theme="dark"] .zfl-cal-value{color:#eef1f8}',
      '.zfl-cal-sub{display:block;font-size:10.5px;color:#637085}',
      'html[data-theme="dark"] .zfl-cal-sub{color:#9aa6ba}',
      '.zfl-metrics{display:flex;flex-wrap:wrap;gap:6px 12px;margin-top:9px;font-size:11.5px;color:#4c5769}',
      'html[data-theme="dark"] .zfl-metrics{color:#aab4c8}',
      '.zfl-metric{display:inline-flex;align-items:center;gap:4px}',
      '.zfl-strong{font-weight:800;color:#1b2232}',
      'html[data-theme="dark"] .zfl-strong{color:#eef1f8}',
      '.zfl-forecast{margin-top:10px}',
      '.zfl-forecast-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:11px;color:#5b6679}',
      'html[data-theme="dark"] .zfl-forecast-head{color:#9aa6ba}',
      '.zfl-forecast-bars{display:flex;align-items:flex-end;gap:3px;height:54px;margin-top:5px;border-bottom:1px solid var(--line,#d8d6ce);padding:0 2px}',
      'html[data-theme="dark"] .zfl-forecast-bars{border-bottom-color:rgba(255,255,255,.12)}',
      '.zfl-forecast-slot{flex:1 1 0;min-width:0;height:100%;display:flex;flex-direction:column;justify-content:flex-end}',
      '.zfl-forecast-bar{display:block;width:100%;background:#2c65e9;border-radius:2px 2px 0 0;min-height:2px}',
      '.zfl-forecast-bar.is-zero{background:#d8d6ce}',
      'html[data-theme="dark"] .zfl-forecast-bar.is-zero{background:#2a2f3d}',
      '.zfl-forecast-bar.is-leech{background:#9b3f35}',
      '.zfl-forecast-note{margin:5px 0 0;font-size:10.5px;color:#637085}',
      'html[data-theme="dark"] .zfl-forecast-note{color:#9aa6ba}',
      '.zfl-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}',
      '.zfl-typed-card .zfl-typed-prompt{margin:0 0 10px;font-size:16px;font-weight:750;line-height:1.4;color:#171d2b;overflow-wrap:anywhere}',
      'html[data-theme="dark"] .zfl-typed-card .zfl-typed-prompt{color:#f1f4fa}',
      '.zfl-typed-text{margin:0 0 8px;font-size:13.5px;line-height:1.55;color:#394456;overflow-wrap:anywhere}',
      'html[data-theme="dark"] .zfl-typed-text{color:#c3ccdb}',
      '.zfl-field{display:flex;flex-direction:column;gap:4px;margin-top:8px}',
      '.zfl-label{font-size:11.5px;font-weight:750;color:#4c5769}',
      'html[data-theme="dark"] .zfl-label{color:#aab4c8}',
      '.zfl-input,.zfl-textarea,.zfl-blank{font:inherit;font-size:13.5px;color:#1b2232;background:#fff;border:1px solid var(--line-strong,#c9c7be);border-radius:8px;padding:8px 10px}',
      'html[data-theme="dark"] .zfl-input,html[data-theme="dark"] .zfl-textarea,html[data-theme="dark"] .zfl-blank{background:#141720;border-color:rgba(255,255,255,.17);color:#e9eef8}',
      '.zfl-input{min-width:0;width:100%;box-sizing:border-box}',
      '.zfl-textarea{width:100%;min-height:78px;box-sizing:border-box;resize:vertical}',
      '.zfl-blank{min-width:110px;width:auto;border-radius:6px;padding:4px 7px;margin:0 3px;font-weight:650}',
      '.zfl-cloze-item{padding:8px 10px;border:1px solid var(--line,#d8d6ce);border-radius:8px;background:#faf9f6;margin-top:7px;line-height:1.9;font-size:13.5px;color:#1b2232;overflow-wrap:anywhere}',
      'html[data-theme="dark"] .zfl-cloze-item{background:#191c25;border-color:rgba(255,255,255,.1);color:#e9eef8}',
      '.zfl-steps{margin:6px 0 0;padding-left:18px;font-size:12.5px;line-height:1.5;color:#4c5769}',
      'html[data-theme="dark"] .zfl-steps{color:#aab4c8}',
      '.zfl-code{margin:8px 0 0;border:1px solid var(--line,#d8d6ce);border-radius:8px;background:#faf9f6;padding:6px;overflow:auto;max-height:240px}',
      'html[data-theme="dark"] .zfl-code{background:#191c25;border-color:rgba(255,255,255,.1)}',
      '.zfl-code-row{display:flex;align-items:flex-start;gap:8px;padding:1px 0;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.5;color:#1b2232}',
      'html[data-theme="dark"] .zfl-code-row{color:#e9eef8}',
      '.zfl-line-btn{flex:0 0 auto;min-width:26px;height:22px;padding:0 5px;border:1px solid var(--line-strong,#c9c7be);border-radius:5px;background:#fff;color:#394456;font:inherit;font-size:10.5px;font-weight:700;cursor:pointer}',
      'html[data-theme="dark"] .zfl-line-btn{background:#141720;border-color:rgba(255,255,255,.17);color:#c3ccdb}',
      '.zfl-line-btn.is-marked{background:#151a24;border-color:#151a24;color:#fff}',
      'html[data-theme="dark"] .zfl-line-btn.is-marked{background:#2c65e9;border-color:#4479f2;color:#fff}',
      '.zfl-code-line-text{white-space:pre-wrap;overflow-wrap:anywhere;flex:1 1 auto}',
      '.zfl-typed-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}',
      '.zfl-rubric{margin:6px 0 0;padding-left:18px;font-size:12.5px;line-height:1.5;color:#4c5769}',
      'html[data-theme="dark"] .zfl-rubric{color:#aab4c8}',
      '.zfl-typed-card .review-feedback{margin-top:12px}',
      '.zfl-exam-misses{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:8px 0 2px}',
      '.zfl-exam-misses-status{font-size:12px;font-weight:650;color:#4c5769}',
      'html[data-theme="dark"] .zfl-exam-misses-status{color:#aab4c8}',
      '.zfl-exam-misses-status.is-error{color:#8f3227}',
      'html[data-theme="dark"] .zfl-exam-misses-status.is-error{color:#ffb4a8}'
    ].join('');
    var style = document.createElement('style');
    style.id = 'zfl-style';
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  function buildInsightsCard(data) {
    var card = el('section', 'zfl-insights');
    card.setAttribute('data-zfl-insights', '1');
    card.appendChild(el('div', 'zfl-insights-title', 'Review calibration and forecast'));
    var cal = data.calibration || {};
    var grid = el('div', 'zfl-cal-grid');
    var defs = [['sure', 'Sure'], ['unsure', 'Not sure'], ['guess', 'Guess']];
    defs.forEach(function (def) {
      var b = cal[def[0]] || {};
      var acc = (b.accuracy === null || b.accuracy === undefined) ? '-' : (String(b.accuracy) + '%');
      var cell = el('div', 'zfl-cal-cell');
      cell.appendChild(el('span', 'zfl-cal-label', def[1]));
      cell.appendChild(el('span', 'zfl-cal-value', acc));
      var attempts = Number(b.attempts) || 0;
      var correct = Number(b.correct) || 0;
      cell.appendChild(el('span', 'zfl-cal-sub', attempts ? (correct + ' of ' + attempts + ' correct') : 'No attempts yet'));
      grid.appendChild(cell);
    });
    card.appendChild(grid);

    var metrics = el('div', 'zfl-metrics');
    var sureWrong = Number(data.sure_but_wrong_count != null ? data.sure_but_wrong_count : (cal.sure_but_wrong_count || 0));
    var leech = Number(data.leech_count) || 0;
    var reteach = Number(data.needs_reteach_count) || 0;
    var m1 = el('span', 'zfl-metric');
    m1.appendChild(el('span', '', 'Sure but wrong:'));
    m1.appendChild(el('span', 'zfl-strong', String(sureWrong)));
    metrics.appendChild(m1);
    var m2 = el('span', 'zfl-metric');
    m2.appendChild(el('span', '', 'Needs re-teach:'));
    m2.appendChild(el('span', 'zfl-strong', String(reteach)));
    metrics.appendChild(m2);
    var m3 = el('span', 'zfl-metric');
    m3.appendChild(el('span', '', 'Leeches:'));
    m3.appendChild(el('span', 'zfl-strong', String(leech)));
    metrics.appendChild(m3);
    if (data.forecast && data.forecast.estimated_retention_percent !== null && data.forecast.estimated_retention_percent !== undefined) {
      var m4 = el('span', 'zfl-metric');
      m4.appendChild(el('span', '', 'Estimated recall:'));
      m4.appendChild(el('span', 'zfl-strong', String(data.forecast.estimated_retention_percent) + '%'));
      metrics.appendChild(m4);
    }
    card.appendChild(metrics);

    var forecast = data.forecast || {};
    var buckets = Array.isArray(forecast.buckets) ? forecast.buckets : [];
    if (buckets.length) {
      var fwrap = el('div', 'zfl-forecast');
      var head = el('div', 'zfl-forecast-head');
      head.appendChild(el('span', '', 'Next ' + buckets.length + ' days due'));
      head.appendChild(el('span', '', 'Estimated'));
      fwrap.appendChild(head);
      var maxDue = 1;
      buckets.forEach(function (b) { maxDue = Math.max(maxDue, Number(b.due) || 0); });
      var bars = el('div', 'zfl-forecast-bars');
      bars.setAttribute('role', 'img');
      var labelParts = [];
      buckets.forEach(function (b) { labelParts.push((b.day === 0 ? 'Today' : b.date) + ' ' + (Number(b.due) || 0) + ' due' + ((Number(b.leech) || 0) ? ', ' + b.leech + ' leech' : '')); });
      bars.setAttribute('aria-label', 'Review forecast: ' + labelParts.join('; '));
      buckets.forEach(function (b) {
        var due = Number(b.due) || 0;
        var leechN = Number(b.leech) || 0;
        var slot = el('span', 'zfl-forecast-slot');
        var bar = el('span', 'zfl-forecast-bar' + (due <= 0 ? ' is-zero' : '') + (leechN > 0 ? ' is-leech' : ''));
        bar.setAttribute('aria-hidden', 'true');
        bar.style.height = due <= 0 ? '2px' : Math.max(4, Math.round(due / maxDue * 100)) + '%';
        slot.appendChild(bar);
        slot.setAttribute('title', (b.day === 0 ? 'Today' : b.date) + ': ' + due + ' due');
        bars.appendChild(slot);
      });
      fwrap.appendChild(bars);
      var list = el('ul', 'zfl-forecast-list zfl-sr-only');
      list.setAttribute('aria-label', 'Review forecast by day');
      buckets.forEach(function (b) {
        var due = Number(b.due) || 0;
        var leechN = Number(b.leech) || 0;
        list.appendChild(el('li', '', (b.day === 0 ? 'Today' : b.date) + ': ' + due + ' due' + (leechN ? ', ' + leechN + ' leech' : '')));
      });
      fwrap.appendChild(list);
      if (forecast.estimated_retention_percent !== null && forecast.estimated_retention_percent !== undefined) {
        fwrap.appendChild(el('p', 'zfl-forecast-note', 'Estimated recall ' + forecast.estimated_retention_percent + '% from past review intervals. Schedules are not changed by this forecast.'));
      }
      card.appendChild(fwrap);
    }
    return card;
  }

  function fetchInsights(cb) {
    var now = Date.now();
    if (insightsCache.data && (now - insightsCache.at) < 30000) { cb(insightsCache.data); return; }
    if (insightsCache.pending) { insightsCache.waiters.push(cb); return; }
    insightsCache.waiters.push(cb);
    insightsCache.pending = fetch('/api/review/insights', { credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (d && d.ok) { insightsCache.data = d; insightsCache.at = Date.now(); }
        return d && d.ok ? d : null;
      })
      .catch(function () { return null; })
      .then(function (data) {
        insightsCache.pending = null;
        var waiters = insightsCache.waiters;
        insightsCache.waiters = [];
        waiters.forEach(function (fn) { try { fn(data || insightsCache.data); } catch (e) {} });
      });
  }

  function injectInsightsInto(host, data) {
    if (!host || !data) return;
    var existing = null;
    for (var i = 0; i < host.children.length; i++) {
      if (host.children[i].classList && host.children[i].classList.contains('zfl-insights')) { existing = host.children[i]; break; }
    }
    if (existing && existing.getAttribute('data-zfl-ready') === '1') return;
    var card = buildInsightsCard(data);
    card.setAttribute('data-zfl-ready', '1');
    if (existing && existing.parentNode === host) host.replaceChild(card, existing);
    else host.appendChild(card);
  }

  function maybeInjectInsights() {
    if (!document.body) return;
    var pageReview = document.getElementById('pageReview');
    if (pageReview && document.body.dataset && document.body.dataset.page === 'review' && pageReview.querySelector('.pg-stats')) {
      var hasPageCard = false;
      for (var i = 0; i < pageReview.children.length; i++) {
        if (pageReview.children[i].classList && pageReview.children[i].classList.contains('zfl-insights') && pageReview.children[i].getAttribute('data-zfl-ready') === '1') hasPageCard = true;
      }
      if (!hasPageCard) {
        fetchInsights(function (data) {
          if (!data) return;
          var host = document.getElementById('pageReview');
          if (host && document.body && document.body.dataset && document.body.dataset.page === 'review' && host.querySelector('.pg-stats')) {
            injectInsightsInto(host, data);
          }
        });
      }
    }
    var ov = document.getElementById('reviewOverlay');
    var body = document.getElementById('reviewBody');
    if (ov && body && !ov.hidden && body.children.length > 0) {
      var onlyLoading = body.children.length === 1 && body.firstElementChild && body.firstElementChild.classList && body.firstElementChild.classList.contains('pg-loading');
      var hasOverlayCard = false;
      for (var j = 0; j < body.children.length; j++) {
        if (body.children[j].classList && body.children[j].classList.contains('zfl-insights') && body.children[j].getAttribute('data-zfl-ready') === '1') hasOverlayCard = true;
      }
      if (!onlyLoading && !hasOverlayCard) {
        fetchInsights(function (data) {
          if (!data) return;
          var ov2 = document.getElementById('reviewOverlay');
          var body2 = document.getElementById('reviewBody');
          if (!ov2 || !body2 || ov2.hidden || body2.children.length === 0) return;
          var onlyLoading2 = body2.children.length === 1 && body2.firstElementChild && body2.firstElementChild.classList && body2.firstElementChild.classList.contains('pg-loading');
          if (!onlyLoading2) injectInsightsInto(body2, data);
        });
      }
    }
  }

  function examMissEntry(examId) {
    var key = String(examId);
    if (!examMissState[key]) examMissState[key] = { status: 'idle', added: 0, existing: 0, message: '' };
    return examMissState[key];
  }

  function paintExamMisses(container, button, statusNode, state) {
    button.disabled = false;
    button.classList.remove('is-pending');
    statusNode.classList.remove('is-error');
    if (state.status === 'pending') {
      button.disabled = true;
      button.classList.add('is-pending');
      button.textContent = 'Adding missed questions...';
      statusNode.textContent = 'Adding missed questions to your review queue.';
    } else if (state.status === 'done') {
      button.disabled = true;
      if (state.added > 0) button.textContent = 'Added ' + state.added + ' to review';
      else if (state.existing > 0) button.textContent = 'Already in review';
      else button.textContent = 'Nothing to add';
      var parts = [];
      if (state.added > 0) parts.push('Added ' + state.added + (state.added === 1 ? ' missed question' : ' missed questions') + ' to review.');
      if (state.existing > 0) parts.push(state.existing + ' already in review.');
      statusNode.textContent = parts.join(' ') || 'No missed questions to add.';
    } else if (state.status === 'error') {
      button.textContent = 'Add missed questions to review';
      statusNode.textContent = state.message || 'Could not add missed questions. Try again.';
      statusNode.classList.add('is-error');
    } else {
      button.textContent = 'Add missed questions to review';
      statusNode.textContent = '';
    }
  }

  function maybeInjectExamMisses() {
    if (!window.ZivoExam || typeof window.ZivoExam.state !== 'function') return;
    var state = safeGet(function () { return window.ZivoExam.state(); });
    if (!state || !state.open || state.status !== 'submitted' || !state.id) return;
    var examBody = document.getElementById('examBody');
    if (!examBody) return;
    var score = state.score || {};
    var missed = (Number(score.wrong) || 0) + (Number(score.unanswered) || 0);
    if (missed <= 0) return;
    var examId = String(state.id);
    var existing = examBody.querySelector('[data-zfl-exam-misses]');
    if (existing && existing.getAttribute('data-zfl-exam-id') === examId) return;
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    var entry = examMissEntry(examId);
    var row = el('div', 'zfl-exam-misses');
    row.setAttribute('data-zfl-exam-misses', '1');
    row.setAttribute('data-zfl-exam-id', examId);
    var button = el('button', 'pg-btn is-sm zfl-exam-misses-btn', 'Add missed questions to review');
    button.type = 'button';
    button.id = 'zflExamMissesBtn';
    var statusNode = el('span', 'zfl-exam-misses-status');
    statusNode.setAttribute('role', 'status');
    row.appendChild(button);
    row.appendChild(statusNode);
    paintExamMisses(row, button, statusNode, entry);
    var note = null;
    var notes = examBody.querySelectorAll('.exam-note');
    for (var i = 0; i < notes.length; i++) {
      if ((notes[i].textContent || '').indexOf('Nothing was added to your review queue automatically') !== -1) { note = notes[i]; break; }
    }
    if (note && note.parentNode) note.parentNode.insertBefore(row, note.nextSibling);
    else {
      var acts = examBody.querySelector('.exam-nav');
      if (acts && acts.parentNode) acts.parentNode.insertBefore(row, acts);
      else examBody.appendChild(row);
    }
    button.addEventListener('click', function () {
      var cur = examMissEntry(examId);
      if (cur.status === 'pending') return;
      cur.status = 'pending'; cur.message = '';
      paintExamMisses(row, button, statusNode, cur);
      fetch('/api/exams/' + encodeURIComponent(examId) + '/review-misses', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, d: d || {} }; });
      }).then(function (res) {
        if (res.ok && res.d && res.d.ok) {
          cur.status = 'done';
          cur.added = Number(res.d.added) || 0;
          cur.existing = Number(res.d.existing) || 0;
          paintExamMisses(row, button, statusNode, cur);
          try { if (window.ZivoReview && typeof window.ZivoReview.refreshBadge === 'function') window.ZivoReview.refreshBadge(); } catch (e) {}
          try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e2) {}
        } else {
          cur.status = 'error';
          if (res.status === 409) cur.message = (res.d && res.d.error) || 'Submit the exam before adding missed questions.';
          else if (res.status === 404) cur.message = 'Exam not found.';
          else cur.message = (res.d && res.d.error) || 'Could not add missed questions. Try again.';
          paintExamMisses(row, button, statusNode, cur);
        }
      }).catch(function () {
        cur.status = 'error';
        cur.message = 'Could not add missed questions. Try again.';
        paintExamMisses(row, button, statusNode, cur);
      });
    });
  }

  // ---------------------------------------------------------------------
  // Typed review cards
  // ---------------------------------------------------------------------
  function kindLabel(kind) {
    return { cloze: 'Cloze', shortanswer: 'Short answer', worked: 'Worked solution', codereview: 'Code review', oral: 'Say it back', mnemonic: 'Number memory' }[kind] || 'Review card';
  }

  function getReviewStateSafe() {
    try { if (typeof reviewState !== 'undefined' && reviewState) return reviewState; } catch (e) {}
    return null;
  }

  function ensureDraft(st, item) {
    if (!st._zflDraft || st._zflDraft.itemId !== item.id) {
      var payload = item.payload && typeof item.payload === 'object' ? item.payload : {};
      var blanks = 0;
      if (Array.isArray(payload.items)) {
        payload.items.forEach(function (it) { blanks += Number(it && it.blank_count) || 0; });
      }
      st._zflDraft = {
        itemId: item.id,
        values: new Array(blanks).fill(''),
        text: '',
        marked: [],
        explanation: '',
        verdictChoice: ''
      };
    }
    return st._zflDraft;
  }

  function renderTypedReview(body, st, item) {
    var payload = item.payload && typeof item.payload === 'object' ? item.payload : {};
    var draft = ensureDraft(st, item);
    var total = st.items.length;
    var progress = el('div', 'review-progress-row zfl-progress');
    progress.appendChild(el('span', 'review-progress-label', 'Item ' + (st.index + 1) + ' of ' + total));
    progress.appendChild(el('span', 'review-pill', kindLabel(item.kind)));
    if (item.topic) progress.appendChild(el('span', 'review-topic-pill', item.topic));
    body.appendChild(progress);

    var card = el('div', 'review-card zfl-typed-card');
    var res = st.result;
    var disabled = !!st.submitting || !!res;

    function addError() {
      if (st.submitError) {
        var err = el('p', 'review-inline-error', st.submitError);
        err.setAttribute('role', 'alert');
        card.appendChild(err);
      }
    }

    function submit(url, payloadObj, kind) {
      if (st.submitting || st.result) return;
      if (!url) {
        st.submitError = 'This card type is not supported yet.';
        doRenderOverlay();
        return;
      }
      st.submitting = true;
      st.submitError = '';
      doRenderOverlay();
      var elapsed = Math.max(0, Date.now() - (st.itemShownAt || Date.now()));
      var outbound = Object.assign({ item_id: item.id, elapsed_ms: elapsed }, payloadObj || {});
      fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(outbound)
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, d: d || {} }; });
      }).then(function (resp) {
        if (getReviewStateSafe() !== st) return;
        if (!resp.ok || !resp.d || !resp.d.ok) throw new Error((resp.d && resp.d.error) || 'Could not check that answer');
        st.submitting = false;
        st.result = resp.d;
        st.submitError = '';
        if (resp.d.summary) {
          st.summary = resp.d.summary;
          st.data = Object.assign({}, st.data || {}, { summary: resp.d.summary });
          try { if (typeof updateReviewBadgeFromSummary === 'function') updateReviewBadgeFromSummary(resp.d.summary); } catch (e) {}
        }
        st.doneCount = (Number(st.doneCount) || 0) + 1;
        if (resp.d.correct) st.correctCount = (Number(st.correctCount) || 0) + 1;
        else st.againCount = (Number(st.againCount) || 0) + 1;
        st.mastery = null;
        doRenderOverlay();
        var nextBtn = document.getElementById('reviewNextBtn');
        if (nextBtn) { try { nextBtn.focus({ preventScroll: true }); } catch (e) {} }
        if (resp.d.sure_but_wrong) {
          var rem = document.getElementById('zflSureWrongNote');
          if (rem && rem.scrollIntoView) { try { rem.scrollIntoView({ block: 'nearest' }); } catch (e2) {} }
        }
      }).catch(function (e) {
        if (getReviewStateSafe() !== st) return;
        st.submitting = false;
        st.submitError = (e && e.message) ? String(e.message) : 'Could not check that answer';
        doRenderOverlay();
      });
    }

    function advance() {
      try { if (typeof reviewAdvance === 'function') { reviewAdvance(); return; } } catch (e) {}
      st.index = (Number(st.index) || 0) + 1;
      st.selected = null; st.result = null; st.revealed = false; st.submitting = false; st.gradesBusy = false;
      st.confidence = null; st.hintsUsed = 0; st.remedyState = null; st.submitError = '';
      st._zflDraft = null;
      st.itemShownAt = Date.now();
      if (st.index >= st.items.length) st.finished = true;
      doRenderOverlay();
    }

    function feedbackBlock() {
      if (!res) return;
      var ok = !!res.correct;
      var fb = el('div', 'review-feedback zfl-feedback ' + (ok ? 'is-correct' : 'is-wrong'));
      fb.setAttribute('role', 'status');
      var lead = ok ? 'Correct. ' : (res.grade === 'hard' ? 'Partly there. ' : 'Not quite. ');
      fb.appendChild(el('strong', '', lead));
      var extra = '';
      if (!ok && res.detail && res.detail.reason) extra += String(res.detail.reason) + ' ';
      if (!ok && res.detail && res.detail.grade && res.detail.grade.reason) extra += String(res.detail.grade.reason) + ' ';
      if (res.explanation) extra += String(res.explanation);
      if (extra) fb.appendChild(document.createTextNode(extra.trim()));
      card.appendChild(fb);
      if (res.sure_but_wrong) {
        var note = el('p', 'review-inline-error', 'You were sure and missed this one, so it goes back into re-teaching.');
        note.id = 'zflSureWrongNote';
        card.appendChild(note);
      }
      if (Array.isArray(res.covered) || Array.isArray(res.missed)) {
        var cov = Array.isArray(res.covered) ? res.covered : [];
        var mis = Array.isArray(res.missed) ? res.missed : [];
        if (cov.length) card.appendChild(el('p', 'zfl-typed-text', 'Covered: ' + cov.join('; ')));
        if (mis.length) card.appendChild(el('p', 'zfl-typed-text', 'Still to mention: ' + mis.join('; ')));
        if (res.percent !== undefined && res.percent !== null) card.appendChild(el('p', 'zfl-typed-text', 'Rubric score: ' + res.percent + '%.'));
      }
      var acts = el('div', 'review-actions');
      var next = el('button', 'pg-btn is-primary', st.index + 1 >= total ? 'Finish review' : 'Next item');
      next.type = 'button'; next.id = 'reviewNextBtn';
      next.addEventListener('click', advance);
      acts.appendChild(next);
      card.appendChild(acts);
    }

    if (item.kind === 'cloze') {
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', item.prompt || 'Fill in the blanks'));
      var items = Array.isArray(payload.items) ? payload.items : [];
      var flat = 0;
      items.forEach(function (it, idx) {
        var wrap = el('div', 'zfl-cloze-item');
        var segs = Array.isArray(it && it.segments) ? it.segments : [{ type: 'text', text: String((it && it.text) || '') }];
        segs.forEach(function (seg) {
          if (!seg) return;
          if (seg.type === 'blank') {
            var input = el('input', 'zfl-blank');
            input.type = 'text';
            input.autocomplete = 'off';
            input.setAttribute('aria-label', 'Blank ' + (flat + 1));
            input.value = draft.values[flat] || '';
            input.disabled = disabled;
            (function (pos) {
              input.addEventListener('input', function () { draft.values[pos] = input.value; });
            })(flat);
            wrap.appendChild(input);
            flat += 1;
          } else {
            wrap.appendChild(document.createTextNode(String(seg.text || '')));
          }
        });
        card.appendChild(wrap);
      });
      if (!res && !st.submitting) {
        var cActs = el('div', 'zfl-typed-actions');
        var cBtn = el('button', 'pg-btn is-primary', 'Check');
        cBtn.type = 'button';
        cBtn.addEventListener('click', function () {
          submit('/api/review/attempt', { response: draft.values.slice() }, item.kind);
        });
        cActs.appendChild(cBtn);
        card.appendChild(cActs);
      }
      if (st.submitting) card.appendChild(el('p', 'review-progress-label', 'Checking your answer...'));
      addError(); feedbackBlock();
    } else if (item.kind === 'shortanswer' || item.kind === 'worked') {
      var heading = item.kind === 'worked' ? (payload.problem || item.prompt || 'Worked problem') : (payload.prompt || item.prompt || 'Short answer');
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', heading));
      if (item.kind === 'worked' && Array.isArray(payload.steps) && payload.steps.length) {
        var steps = el('ol', 'zfl-steps');
        payload.steps.forEach(function (s) {
          if (!s) return;
          var li = el('li', '', String(s.title || ''));
          if (s.detail) li.appendChild(document.createTextNode(' - ' + String(s.detail)));
          if (s.expr) li.appendChild(document.createTextNode(' (' + String(s.expr) + ')'));
          steps.appendChild(li);
        });
        card.appendChild(steps);
      }
      var inputWrap = el('div', 'zfl-field');
      inputWrap.appendChild(el('label', 'zfl-label', item.kind === 'worked' ? 'Final answer' : 'Your answer'));
      var txtInput = el('input', 'zfl-input');
      txtInput.type = 'text';
      txtInput.autocomplete = 'off';
      txtInput.value = draft.text || '';
      txtInput.disabled = disabled;
      txtInput.addEventListener('input', function () { draft.text = txtInput.value; });
      txtInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') { ev.preventDefault(); if (!st.submitting && !st.result) submit('/api/review/attempt', { response: draft.text }, item.kind); }
      });
      inputWrap.appendChild(txtInput);
      card.appendChild(inputWrap);
      if (!res && !st.submitting) {
        var tActs = el('div', 'zfl-typed-actions');
        var tBtn = el('button', 'pg-btn is-primary', 'Check');
        tBtn.type = 'button';
        tBtn.addEventListener('click', function () {
          if (!String(draft.text || '').trim()) { st.submitError = 'Type an answer first.'; doRenderOverlay(); return; }
          submit('/api/review/attempt', { response: draft.text }, item.kind);
        });
        tActs.appendChild(tBtn);
        card.appendChild(tActs);
      }
      if (st.submitting) card.appendChild(el('p', 'review-progress-label', 'Checking your answer...'));
      addError(); feedbackBlock();
    } else if (item.kind === 'codereview') {
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', payload.title || item.prompt || 'Find the bug'));
      if (payload.prompt) card.appendChild(el('p', 'zfl-typed-text', payload.prompt));
      if (payload.language) card.appendChild(el('p', 'zfl-label', String(payload.language)));
      var isV2 = Number(payload.v) === 2;
      if (isV2) {
        var vRow = el('div', 'zfl-typed-actions cr2-verdict-row');
        [['sound', 'Looks right'], ['buggy', 'Has a bug']].forEach(function (pair) {
          var vb = el('button', 'cr2-verdict' + (draft.verdictChoice === pair[0] ? ' is-chosen' : ''), pair[1]);
          vb.type = 'button';
          vb.disabled = disabled;
          vb.setAttribute('aria-pressed', draft.verdictChoice === pair[0] ? 'true' : 'false');
          vb.addEventListener('click', function () {
            draft.verdictChoice = pair[0];
            if (pair[0] === 'sound') draft.marked = [];
            doRenderOverlay();
          });
          vRow.appendChild(vb);
        });
        card.appendChild(vRow);
      }
      var code = String(payload.code || '');
      var lines = code.split('\n');
      var codeBox = el('div', 'zfl-code');
      lines.forEach(function (lineText, idx) {
        var lineNo = idx + 1;
        var rowEl = el('div', 'zfl-code-row');
        var mark = el('button', 'zfl-line-btn' + (draft.marked.indexOf(lineNo) !== -1 ? ' is-marked' : ''), String(lineNo));
        mark.type = 'button';
        mark.setAttribute('aria-label', 'Mark line ' + lineNo);
        mark.setAttribute('aria-pressed', draft.marked.indexOf(lineNo) !== -1 ? 'true' : 'false');
        mark.disabled = disabled || (isV2 && draft.verdictChoice !== 'buggy');
        mark.addEventListener('click', function () {
          var pos = draft.marked.indexOf(lineNo);
          if (pos === -1) draft.marked.push(lineNo); else draft.marked.splice(pos, 1);
          draft.marked.sort(function (a, b) { return a - b; });
          mark.classList.toggle('is-marked', draft.marked.indexOf(lineNo) !== -1);
          mark.setAttribute('aria-pressed', draft.marked.indexOf(lineNo) !== -1 ? 'true' : 'false');
        });
        rowEl.appendChild(mark);
        rowEl.appendChild(el('span', 'zfl-code-line-text', lineText || ' '));
        codeBox.appendChild(rowEl);
      });
      card.appendChild(codeBox);
      var expWrap = el('div', 'zfl-field');
      expWrap.appendChild(el('label', 'zfl-label', 'What goes wrong and why?'));
      var area = el('textarea', 'zfl-textarea');
      area.value = draft.explanation || '';
      area.disabled = disabled;
      area.setAttribute('aria-label', 'Explanation of the bug');
      area.addEventListener('input', function () { draft.explanation = area.value; });
      expWrap.appendChild(area);
      card.appendChild(expWrap);
      if (!res && !st.submitting) {
        var crActs = el('div', 'zfl-typed-actions');
        var checkBtn = el('button', 'pg-btn is-primary', 'Check');
        checkBtn.type = 'button';
        checkBtn.addEventListener('click', function () {
          if (isV2 && !draft.verdictChoice) { st.submitError = 'Choose Looks right or Has a bug first.'; doRenderOverlay(); return; }
          if (isV2 && draft.verdictChoice === 'buggy' && !draft.marked.length) { st.submitError = 'Mark the root-cause line.'; doRenderOverlay(); return; }
          var resp = { marked: draft.marked.slice(), explanation: draft.explanation || '', action: 'check' };
          if (isV2) resp.verdict_choice = draft.verdictChoice;
          submit('/api/review/attempt', { response: resp }, item.kind);
        });
        var revealBtn = el('button', 'pg-btn', 'Reveal answer');
        revealBtn.type = 'button';
        revealBtn.addEventListener('click', function () {
          var respR = { marked: draft.marked.slice(), explanation: draft.explanation || '', action: 'reveal' };
          if (isV2) respR.verdict_choice = draft.verdictChoice || undefined;
          submit('/api/review/attempt', { response: respR }, item.kind);
        });
        crActs.appendChild(checkBtn);
        crActs.appendChild(revealBtn);
        card.appendChild(crActs);
      }
      if (st.submitting) card.appendChild(el('p', 'review-progress-label', 'Checking your answer...'));
      addError(); feedbackBlock();
    } else if (item.kind === 'oral') {
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', payload.prompt || item.prompt || 'Say it back'));
      var rubric = Array.isArray(payload.rubric) ? payload.rubric : [];
      if (rubric.length) {
        var rlist = el('ul', 'zfl-rubric');
        rubric.forEach(function (pt) {
          rlist.appendChild(el('li', '', String((pt && pt.label) || pt || '')));
        });
        card.appendChild(rlist);
      }
      var oWrap = el('div', 'zfl-field');
      oWrap.appendChild(el('label', 'zfl-label', 'Your explanation (20 to 4000 characters)'));
      var oArea = el('textarea', 'zfl-textarea');
      oArea.value = draft.text || '';
      oArea.disabled = disabled;
      oArea.setAttribute('aria-label', 'Say it back in your own words');
      oArea.addEventListener('input', function () { draft.text = oArea.value; });
      oWrap.appendChild(oArea);
      card.appendChild(oWrap);
      if (!res && !st.submitting) {
        var oActs = el('div', 'zfl-typed-actions');
        var oBtn = el('button', 'pg-btn is-primary', 'Check explanation');
        oBtn.type = 'button';
        oBtn.addEventListener('click', function () {
          var val = String(draft.text || '').trim();
          if (val.length < 20) { st.submitError = 'Write at least 20 characters.'; doRenderOverlay(); return; }
          if (val.length > 4000) { st.submitError = 'Keep your explanation under 4000 characters.'; doRenderOverlay(); return; }
          submit('/api/review/say_back/attempt', { text: val }, item.kind);
        });
        oActs.appendChild(oBtn);
        card.appendChild(oActs);
      }
      if (st.submitting) card.appendChild(el('p', 'review-progress-label', 'Checking your explanation...'));
      addError(); feedbackBlock();
    } else if (item.kind === 'mnemonic') {
      var mode = String(payload.mode || '').toLowerCase();
      var headingText = '';
      if (mode === 'digit_to_peg') headingText = 'Which peg is ' + String(item.prompt || '') + '?';
      else if (mode === 'peg_to_digit') headingText = String(payload.character || item.prompt || 'Number peg');
      else if (mode === 'scene_to_digits') headingText = 'Which number does this scene stand for?';
      else headingText = item.prompt || 'Number memory';
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', headingText));
      if (mode === 'digit_to_peg') {
        card.appendChild(el('p', 'zfl-typed-text', 'Type the character name or its two initials.'));
      } else if (mode === 'peg_to_digit') {
        if (payload.character) {
          var pegLine = String(payload.character) + (payload.initials ? ' (' + String(payload.initials) + ')' : '') +
            (payload.action ? ' - ' + String(payload.action) : '');
          card.appendChild(el('p', 'zfl-typed-text', pegLine));
        }
        card.appendChild(el('p', 'zfl-typed-text', 'Type the two digits that make this peg.'));
      } else if (mode === 'scene_to_digits') {
        card.appendChild(el('p', 'zfl-typed-text', String(item.prompt || '')));
        var scenePegs = Array.isArray(payload.pegs) ? payload.pegs : [];
        if (scenePegs.length) {
          var scenePegText = scenePegs.map(function (p) {
            return String((p && p.character) || '') + (p && p.action ? ' (' + String(p.action) + ')' : '');
          }).join(' + ');
          if (scenePegText) card.appendChild(el('p', 'zfl-label', scenePegText));
        }
        card.appendChild(el('p', 'zfl-typed-text', 'Type the digits for this scene in order. Leading zeros count.'));
      }
      var mWrap = el('div', 'zfl-field');
      mWrap.appendChild(el('label', 'zfl-label', mode === 'peg_to_digit' || mode === 'scene_to_digits' ? 'Digits' : 'Character or initials'));
      var mInput = el('input', 'zfl-input');
      mInput.type = 'text';
      mInput.autocomplete = 'off';
      mInput.value = draft.text || '';
      mInput.disabled = disabled;
      mInput.addEventListener('input', function () { draft.text = mInput.value; });
      mInput.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          if (!st.submitting && !st.result) {
            if (!String(draft.text || '').trim()) { st.submitError = 'Type an answer first.'; doRenderOverlay(); return; }
            submit('/api/review/attempt', { response: draft.text }, item.kind);
          }
        }
      });
      mWrap.appendChild(mInput);
      card.appendChild(mWrap);
      if (!res && !st.submitting) {
        var mActs = el('div', 'zfl-typed-actions');
        var mBtn = el('button', 'pg-btn is-primary', 'Check');
        mBtn.type = 'button';
        mBtn.addEventListener('click', function () {
          if (!String(draft.text || '').trim()) { st.submitError = 'Type an answer first.'; doRenderOverlay(); return; }
          submit('/api/review/attempt', { response: draft.text }, item.kind);
        });
        mActs.appendChild(mBtn);
        card.appendChild(mActs);
      }
      if (st.submitting) card.appendChild(el('p', 'review-progress-label', 'Checking your answer...'));
      addError(); feedbackBlock();
    } else {
      card.appendChild(el('h3', 'review-question zfl-typed-prompt', item.prompt || 'Review card'));
      card.appendChild(el('p', 'zfl-typed-text', 'This card type is not supported in the review room yet.'));
      if (!res) {
        var skipActs = el('div', 'zfl-typed-actions');
        var skipBtn = el('button', 'pg-btn is-primary', 'Skip for now');
        skipBtn.type = 'button';
        skipBtn.addEventListener('click', advance);
        skipActs.appendChild(skipBtn);
        card.appendChild(skipActs);
      }
    }
    body.appendChild(card);
  }

  function doRenderOverlay() {
    try {
      if (typeof renderReviewOverlay === 'function') { renderReviewOverlay(); return; }
    } catch (e) {}
  }

  function installTypedReviewRenderer() {
    if (typeof window.renderReviewRoom !== 'function' || window.renderReviewRoom.__zflWrapped) return;
    var orig = window.renderReviewRoom;
    function wrapped(body) {
      var st = getReviewStateSafe();
      if (st && body && !st.loading && !st.error && !(st.finished || st.index >= (st.items || []).length) && st.items && st.items[st.index]) {
        var item = st.items[st.index];
        var kind = String(item && item.kind || '').toLowerCase();
        if (kind && kind !== 'quiz' && kind !== 'flashcard') {
          try {
            renderTypedReview(body, st, item);
            return;
          } catch (e) {
            try { body.textContent = ''; } catch (e2) {}
          }
        }
      }
      return orig.apply(this, arguments);
    }
    wrapped.__zflWrapped = true;
    try { window.renderReviewRoom = wrapped; } catch (e) {}
    try { if (typeof renderReviewRoom === 'function') renderReviewRoom = wrapped; } catch (e2) {}
  }

  function scheduleInject() {
    if (observerScheduled) return;
    observerScheduled = true;
    setTimeout(function () {
      observerScheduled = false;
      try { maybeInjectInsights(); } catch (e) {}
      try { maybeInjectExamMisses(); } catch (e2) {}
    }, 0);
  }

  function init() {
    injectStyle();
    installTypedReviewRenderer();
    scheduleInject();
    try {
      var mo = new MutationObserver(function () { scheduleInject(); });
      mo.observe(document.body || document.documentElement, { childList: true, subtree: true });
    } catch (e) {}
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
