/* Zivo Growth feature module: activation starter sheet, bundled sample lesson,
   quota banner/usage pill, weekly review history and follow-through extras,
   recap loose ends on Today, review snooze controls and a calm pacing chip. */
(function () {
  'use strict';
  if (window.__zivoGrowthLoaded) return;
  window.__zivoGrowthLoaded = true;

  var $id = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function safeToast(msg) {
    try { if (typeof toast === 'function') toast(String(msg || '')); } catch (e) {}
  }
  function apiErrLike(res, fallback) {
    try {
      if (res && res.data && res.data.error) return String(res.data.error).slice(0, 240);
    } catch (e) {}
    return fallback || 'Something went wrong.';
  }
  function storageGet(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
  function storageSet(key, val) { try { localStorage.setItem(key, val); } catch (e) {} }
  function sessionGet(key) { try { return sessionStorage.getItem(key); } catch (e) { return null; } }
  function sessionSet(key, val) { try { sessionStorage.setItem(key, val); } catch (e) {} }
  function nav(page) {
    try { if (typeof navigatePage === 'function') navigatePage(page); } catch (e) {}
  }
  function localDayIso() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  function restoreFocus(target) {
    try {
      if (target && document.contains(target) && typeof target.focus === 'function') {
        target.focus({ preventScroll: true });
        return;
      }
    } catch (e) {}
    try {
      var inp = $id('input');
      if (inp && typeof inp.focus === 'function') inp.focus({ preventScroll: true });
    } catch (e) {}
  }
  function trapTab(panel, e) {
    if (!panel || e.key !== 'Tab') return;
    if (typeof uiTrapTab === 'function') { uiTrapTab(panel, e); return; }
    var items = Array.prototype.slice.call(panel.querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'))
      .filter(function (n) { return !n.hidden && n.getClientRects().length > 0; });
    if (!items.length) return;
    var idx = items.indexOf(document.activeElement);
    if (e.shiftKey) {
      if (idx <= 0) { e.preventDefault(); items[items.length - 1].focus(); }
    } else if (idx === -1 || idx === items.length - 1) {
      e.preventDefault(); items[0].focus();
    }
  }
  function makeButton(label, cls, onClick, id) {
    var b = el('button', cls || 'zfg-btn', label);
    b.type = 'button';
    if (id) b.id = id;
    if (typeof onClick === 'function') b.addEventListener('click', onClick);
    return b;
  }
  function setComposerText(text, focus) {
    var inp = $id('input');
    if (!inp) return;
    inp.value = String(text || '');
    try { inp.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    if (focus) { try { inp.focus({ preventScroll: true }); } catch (e) {} }
  }
  function injectStyles() {
    if ($id('zfgStyles')) return;
    var style = el('style');
    style.id = 'zfgStyles';
    style.textContent = [
      '.zfg-overlay{position:fixed;inset:0;z-index:1500;display:flex;align-items:center;justify-content:center;padding:16px;background:rgba(8,10,16,.58)}',
      '.zfg-overlay[hidden]{display:none}',
      '.zfg-panel{width:min(580px,100%);max-height:calc(100dvh - 32px);overflow-y:auto;background:var(--surface,#ffffff);color:var(--ink,#111827);border:1px solid var(--line-strong,#c9c9c3);border-radius:18px;padding:18px}',
      '.zfg-kicker{font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--muted,#6b7280);margin:0 0 4px}',
      '.zfg-title{margin:0 0 6px;font-size:20px;line-height:1.25}',
      '.zfg-sub{margin:0 0 12px;font-size:13px;line-height:1.5;color:var(--muted,#6b7280)}',
      '.zfg-field{display:grid;gap:5px;font-size:12.5px;font-weight:650;margin:0 0 12px}',
      '.zfg-input,.zfg-textarea{width:100%;box-sizing:border-box;padding:9px 11px;border:1px solid var(--line-strong,#c9c9c3);border-radius:10px;background:var(--surface,#ffffff);color:var(--ink,#111827);font:inherit;font-size:14px;line-height:1.4}',
      '.zfg-textarea{min-height:62px;resize:vertical}',
      '.zfg-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}',
      '.zfg-btn{display:inline-flex;align-items:center;justify-content:center;min-height:34px;padding:6px 12px;border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;background:var(--surface,#ffffff);color:var(--ink,#111827);font:inherit;font-size:12.5px;font-weight:650;cursor:pointer;text-align:center}',
      '.zfg-btn:disabled{opacity:.55;cursor:default}',
      '.zfg-btn.is-primary{background:var(--ink,#172317);color:var(--bg,#ffffff);border-color:var(--ink,#172317)}',
      'html[data-theme="dark"] .zfg-btn.is-primary{background:#f2f1ea;color:#172317;border-color:#f2f1ea}',
      '.zfg-quota-banner{max-width:820px;margin:0 auto 8px;padding:10px 12px;border:1px solid #c98a1b;border-radius:12px;background:#fff8e6;color:#4a3600;font-size:12.5px;line-height:1.45;display:flex;flex-wrap:wrap;align-items:center;gap:8px}',
      'html[data-theme="dark"] .zfg-quota-banner{background:#1b1a12;color:#f4e3b2;border-color:#6b5a24}',
      '.zfg-quota-banner.is-warning{border-color:#b08a2e}',
      '.zfg-quota-text{flex:1 1 200px;min-width:0}',
      '.zfg-meter{display:inline-block;width:72px;height:8px;border:1px solid currentColor;border-radius:999px;vertical-align:middle;overflow:hidden}',
      '.zfg-meter span{display:block;height:100%;background:currentColor}',
      '.zfg-usage-row{max-width:820px;margin:0 auto 5px;display:flex;justify-content:flex-end}',
      '.zfg-usage-pill{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;background:var(--surface,#ffffff);color:var(--muted,#6b7280);padding:3px 9px;font:inherit;font-size:11px;font-weight:650;cursor:pointer}',
      '.zfg-usage-pill.is-tight{border-color:#c98a1b;color:#8a5a00}',
      'html[data-theme="dark"] .zfg-usage-pill.is-tight{color:#f4e3b2;border-color:#6b5a24}',
      '.zfg-sample-flow{margin:10px 0 0;padding:0;list-style:none;display:grid;gap:8px}',
      '.zfg-sample-step{display:flex;gap:9px;align-items:flex-start;padding:8px 10px;border:1px solid var(--line,#e2e2dd);border-radius:10px;background:var(--surface-2,#f6f6f3)}',
      '.zfg-step-num{flex:0 0 22px;width:22px;height:22px;display:grid;place-items:center;border:1px solid var(--line-strong,#c9c9c3);border-radius:50%;font-size:11px;font-weight:700}',
      '.zfg-step-main{min-width:0}',
      '.zfg-step-title{display:block;font-size:13px;font-weight:700;margin:0 0 2px}',
      '.zfg-step-detail{display:block;font-size:12.5px;line-height:1.45;color:var(--muted,#6b7280)}',
      '.zfg-check{margin-top:14px;padding-top:12px;border-top:1px solid var(--line,#e2e2dd)}',
      '.zfg-check-q{font-size:14px;font-weight:700;margin:0 0 8px}',
      '.zfg-check-opts{display:grid;gap:6px}',
      '.zfg-check-opt{text-align:left;padding:8px 10px;border:1px solid var(--line-strong,#c9c9c3);border-radius:10px;background:var(--surface,#ffffff);color:var(--ink,#111827);font:inherit;font-size:13px;line-height:1.4;cursor:pointer}',
      '.zfg-check-opt:disabled{cursor:default}',
      '.zfg-check-opt.is-correct{border-color:#2f7d4a;background:#eef8f0;color:#164526}',
      'html[data-theme="dark"] .zfg-check-opt.is-correct{background:#12251a;color:#b9ebc8;border-color:#3d7a55}',
      '.zfg-check-opt.is-wrong{border-color:#a12c1d;background:#fdf1ee;color:#7a1d12}',
      'html[data-theme="dark"] .zfg-check-opt.is-wrong{background:#2a1719;color:#ffb3ab;border-color:#6b2b30}',
      '.zfg-check-feedback{margin:9px 0 0;font-size:12.5px;line-height:1.45;color:var(--muted,#6b7280)}',
      '.zfg-history{margin-top:12px;padding-top:12px;border-top:1px solid var(--line,#e2e2dd)}',
      '.zfg-history-list{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:7px}',
      '.zfg-history-item{padding:8px 10px;border:1px solid var(--line,#e2e2dd);border-radius:10px;background:var(--surface-2,#f6f6f3);font-size:12.5px;line-height:1.45}',
      '.zfg-history-item b{display:block;font-size:12.5px}',
      '.zfg-muted{color:var(--muted,#6b7280);font-size:12px;line-height:1.45;margin:4px 0}',
      '.zfg-subhead{font-size:12.5px;font-weight:700;margin:10px 0 6px}',
      '.zfg-chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}',
      '.zfg-chip{display:inline-flex;gap:4px;align-items:center;padding:4px 9px;border:1px solid var(--line,#e2e2dd);border-radius:999px;background:var(--surface-2,#f6f6f3);font-size:11.5px;color:var(--ink,#111827)}',
      '.zfg-chip b{font-weight:700}',
      '.zfg-pacing-chip{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(110px + env(safe-area-inset-bottom));z-index:89;width:min(520px,calc(100vw - 24px));box-sizing:border-box;padding:10px 12px;border:1px solid var(--line-strong,#c9c9c3);border-radius:12px;background:var(--surface,#ffffff);color:var(--ink,#111827);font-size:12.5px;line-height:1.45;display:flex;flex-wrap:wrap;gap:8px;align-items:center}',
      '.zfg-pacing-text{flex:1 1 200px;min-width:0}',
      '.zfg-review-foot{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:12px;padding-top:10px;border-top:1px solid var(--line,#e2e2dd)}',
      '.zfg-snooze-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:12px;padding-top:10px;border-top:1px solid var(--line,#e2e2dd)}',
      '.zfg-pause-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px;padding-top:10px;border-top:1px solid var(--line,#e2e2dd)}',
      '.zfg-help-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 12px}',
      '.zfg-extras{margin-top:8px}',
      '@media(max-width:520px){.zfg-pacing-chip{bottom:calc(128px + env(safe-area-inset-bottom))}}'
    ].join('\n');
    document.head.appendChild(style);
  }
  injectStyles();

  var origApiJson = (typeof window.apiJson === 'function') ? window.apiJson : null;

  /* -- Quota banner, usage pill and 80 percent warnings ------------------ */
  var METRIC_LABELS = {
    api_calls: 'API requests',
    chat_turns: 'Tutor turns',
    tts_chars: 'Voice characters',
    diagram_jobs: 'Illustrations',
    asr_calls: 'Speech recognition calls',
    global_budget: 'Service budget'
  };
  var METRIC_SHORT = {
    api_calls: 'API',
    chat_turns: 'Turns',
    tts_chars: 'Voice',
    diagram_jobs: 'Illustrations',
    asr_calls: 'Speech',
    global_budget: 'Service'
  };
  var zfgQuota = { banner: null, usage: null };
  function metricLabel(kind) {
    var k = String(kind || '').toLowerCase();
    if (METRIC_LABELS[k]) return METRIC_LABELS[k];
    if (!k) return 'daily quota';
    return k.replace(/_/g, ' ');
  }
  function metricShort(kind) {
    var k = String(kind || '').toLowerCase();
    return METRIC_SHORT[k] || metricLabel(k);
  }
  function resetTextFor(resetAt, retryAfter) {
    if (resetAt) {
      var dt = new Date(resetAt);
      if (!isNaN(dt.getTime())) {
        var time = '';
        try { time = dt.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); } catch (e) {}
        var day = '';
        try { day = dt.toLocaleDateString([], { month: 'short', day: 'numeric' }); } catch (e) {}
        var sameDay = dt.toDateString() === new Date().toDateString();
        if (sameDay && time) return 'Resets today at ' + time + '.';
        if (day && time) return 'Resets ' + day + ' at ' + time + '.';
        if (time) return 'Resets at ' + time + '.';
      }
    }
    if (retryAfter !== null && retryAfter !== undefined && retryAfter !== '' && isFinite(Number(retryAfter)) && Number(retryAfter) > 0) {
      var sec = Number(retryAfter);
      if (sec < 90) return 'Try again in about ' + Math.max(1, Math.round(sec)) + ' seconds.';
      var mins = Math.round(sec / 60);
      if (mins < 90) return 'Try again in about ' + mins + ' minutes.';
      var hrs = Math.round(mins / 60);
      return 'Try again in about ' + hrs + (hrs === 1 ? ' hour.' : ' hours.');
    }
    return '';
  }
  function renderQuotaBanner() {
    var wrap = document.querySelector('.composer-wrap');
    var existing = $id('zfgQuotaBanner');
    var info = zfgQuota.banner;
    if (!wrap || !info) { if (existing && existing.parentNode) existing.parentNode.removeChild(existing); return; }
    var banner = existing;
    if (!banner) {
      banner = el('div', 'zfg-quota-banner');
      banner.id = 'zfgQuotaBanner';
      var composer = wrap.querySelector('.composer');
      if (composer && composer.parentNode === wrap) wrap.insertBefore(banner, composer);
      else wrap.appendChild(banner);
    }
    banner.className = 'zfg-quota-banner' + (info.kind === 'warning' ? ' is-warning' : ' is-error');
    banner.setAttribute('role', info.kind === 'warning' ? 'status' : 'alert');
    banner.textContent = '';
    var label = metricLabel(info.metric);
    var used = (info.used !== null && info.used !== undefined) ? Number(info.used) : null;
    var limit = (info.limit !== null && info.limit !== undefined) ? Number(info.limit) : null;
    var pct = (info.percent !== null && info.percent !== undefined && isFinite(Number(info.percent)))
      ? Number(info.percent)
      : ((used !== null && limit) ? Math.round(used * 100 / limit) : null);
    if (pct !== null) {
      var meter = el('span', 'zfg-meter');
      meter.setAttribute('role', 'img');
      meter.setAttribute('aria-label', label + ': ' + (used !== null ? used : 0) + ' of ' + (limit !== null ? limit : 0) + ' used');
      var fill = el('span');
      fill.style.width = Math.max(0, Math.min(100, Math.round(pct))) + '%';
      meter.appendChild(fill);
      banner.appendChild(meter);
    }
    var text = el('span', 'zfg-quota-text');
    if (info.kind === 'warning') {
      var parts = [];
      if (info.metric && used !== null && limit !== null) {
        parts.push('You have used ' + used + ' of ' + limit + ' ' + label.toLowerCase() + ' today' + (pct !== null ? ' (' + Math.round(pct) + '%).' : '.'));
      } else {
        parts.push(info.message || 'You are close to a daily limit.');
      }
      if (info.resetText) parts.push(info.resetText);
      text.textContent = parts.join(' ');
    } else {
      var msg = info.error ? String(info.error) : 'Daily limit reached.';
      if (used !== null && limit !== null && msg.indexOf(String(limit)) < 0) {
        msg += ' (' + used + ' of ' + limit + ' ' + label.toLowerCase() + ' today)';
      }
      if (info.resetText) msg += ' ' + info.resetText;
      text.textContent = msg;
    }
    banner.appendChild(text);
    var acct = makeButton('Account', 'zfg-btn', function () { nav('account'); });
    acct.setAttribute('aria-label', 'Open Account and usage');
    var dismiss = makeButton('Dismiss', 'zfg-btn', function () {
      zfgQuota.banner = null;
      renderQuotaBanner();
    });
    dismiss.setAttribute('aria-label', 'Dismiss usage notice');
    banner.appendChild(acct);
    banner.appendChild(dismiss);
  }
  function showQuotaBanner(info) {
    if (!info || typeof info !== 'object') return;
    zfgQuota.banner = {
      kind: info.kind === 'warning' ? 'warning' : 'error',
      metric: info.metric || '',
      used: info.used !== undefined ? info.used : null,
      limit: info.limit !== undefined ? info.limit : null,
      percent: info.percent !== undefined ? info.percent : null,
      resetText: info.resetText || '',
      error: info.error || '',
      message: info.message || ''
    };
    try { renderQuotaBanner(); } catch (e) {}
  }
  window.showQuotaBanner = showQuotaBanner;
  function clearErrorBanner() {
    if (zfgQuota.banner && zfgQuota.banner.kind === 'error') {
      zfgQuota.banner = null;
      renderQuotaBanner();
    }
  }
  function isQuotaResult(res) {
    if (!res) return false;
    var d = res.data || {};
    if (res.status === 429) return true;
    if (d.error_code === 'quota_exceeded' || d.error_code === 'global_budget_reached') return true;
    if (d.quota && typeof d.quota === 'object' && (d.quota.kind != null || d.quota.used != null || d.quota.limit != null || d.quota.percent != null)) return true;
    if (d.retry_after != null && (d.reset_at != null || d.quota)) return true;
    return false;
  }
  function handleQuotaResult(res) {
    var d = (res && res.data) || {};
    var q = (d.quota && typeof d.quota === 'object') ? d.quota : {};
    var kind = q.kind || d.kind || d.metric || '';
    var errorCode = d.error_code || q.error_code || '';
    if (errorCode === 'global_budget_reached') kind = kind || 'global_budget';
    if (!kind && d.limit_class) kind = '';
    var resetAt = d.reset_at || q.reset_at || '';
    var retryAfter = d.retry_after != null ? d.retry_after : (q.retry_after_sec != null ? q.retry_after_sec : (q.retry_after != null ? q.retry_after : null));
    var resetText = resetTextFor(resetAt, retryAfter);
    showQuotaBanner({
      kind: 'error',
      metric: kind,
      used: q.used != null ? q.used : d.used,
      limit: q.limit != null ? q.limit : d.limit,
      percent: q.percent != null ? q.percent : d.percent,
      resetText: resetText,
      error: d.error || 'Daily limit reached.'
    });
  }
  function renderUsagePill(best, totalResetAt) {
    var wrap = document.querySelector('.composer-wrap');
    var row = $id('zfgUsageRow');
    if (!wrap || !best) { if (row && row.parentNode) row.parentNode.removeChild(row); return; }
    if (!row) {
      row = el('div', 'zfg-usage-row');
      row.id = 'zfgUsageRow';
      var composer = wrap.querySelector('.composer');
      if (composer && composer.parentNode === wrap) wrap.insertBefore(row, composer);
      else wrap.appendChild(row);
    }
    row.textContent = '';
    var pct = best.percent != null && isFinite(Number(best.percent)) ? Number(best.percent) : Math.round(best.used * 100 / best.limit);
    var b = makeButton('', 'zfg-usage-pill' + (pct >= 80 ? ' is-tight' : ''), function () { nav('account'); }, 'zfgUsagePill');
    b.textContent = '';
    b.appendChild(el('span', '', metricShort(best.kind) + ' ' + best.used + '/' + best.limit));
    b.setAttribute('aria-label', 'Daily ' + metricLabel(best.kind) + ': ' + best.used + ' of ' + best.limit + ' used, ' + Math.round(pct) + ' percent. Open Account.');
    b.title = 'Daily usage. Open Account.';
    row.appendChild(b);
  }
  function loadUsagePill() {
    if (!origApiJson) return Promise.resolve();
    return origApiJson('/api/account/usage').then(function (res) {
      try {
        if (!res || !res.ok || !res.data || !res.data.ok) return res;
        var d = res.data;
        var metrics = (d.metrics && typeof d.metrics === 'object') ? d.metrics : {};
        var best = null;
        var warnings = [];
        var todayIso = localDayIso();
        Object.keys(metrics).forEach(function (k) {
          var m = metrics[k];
          if (!m || typeof m !== 'object' || m.unlimited) return;
          var limit = Number(m.limit || 0);
          if (!limit || limit <= 0) return;
          var used = Number(m.used || 0);
          var pct = m.percent != null ? Number(m.percent) : (used * 100 / limit);
          if (!isFinite(pct)) pct = 0;
          var entry = { kind: k, used: used, limit: limit, percent: pct, resetAt: m.reset_at || d.reset_at || '' };
          if (!best || pct > best.percent) best = entry;
          if (pct >= 80) warnings.push(entry);
        });
        zfgQuota.usage = best ? { metrics: metrics, best: best } : null;
        renderUsagePill(best, d.reset_at || '');
        warnings.sort(function (a, b) { return b.percent - a.percent; });
        var toShow = null;
        for (var wi = 0; wi < warnings.length; wi++) {
          var w = warnings[wi];
          var wkey = 'zivo-quota-warn-' + w.kind + '-' + todayIso;
          if (storageGet(wkey) === '1') continue;
          storageSet(wkey, '1');
          toShow = w;
          break;
        }
        if (toShow && (!zfgQuota.banner || zfgQuota.banner.kind !== 'error')) {
          showQuotaBanner({
            kind: 'warning',
            metric: toShow.kind,
            used: toShow.used,
            limit: toShow.limit,
            percent: toShow.percent,
            resetText: toShow.resetAt ? resetTextFor(toShow.resetAt, null) : ''
          });
        }
      } catch (e) {}
      return res;
    }).catch(function () { return null; });
  }
  if (origApiJson && !window.__zfgApiWrapped) {
    window.__zfgApiWrapped = true;
    window.apiJson = function (url, opts) {
      var p = origApiJson.call(this, url, opts);
      return p.then(function (res) {
        try {
          if (res && res.status === 401) return res;
          if (isQuotaResult(res)) { handleQuotaResult(res); return res; }
          if (res && res.ok) clearErrorBanner();
        } catch (e) {}
        return res;
      });
    };
  }

  /* -- First-run starter sheet ------------------------------------------- */
  var starterState = { opened: false, busy: false, lastFocus: null };
  function starterDismissed() {
    if (storageGet('zivo-starter-dismissed') === '1') return true;
    try {
      if (typeof learnerProfile !== 'undefined' && learnerProfile && learnerProfile.prefs && learnerProfile.prefs.starter_dismissed) return true;
    } catch (e) {}
    return false;
  }
  function markStarterDismissedLocal() {
    storageSet('zivo-starter-dismissed', '1');
    try {
      if (typeof learnerProfile !== 'undefined' && learnerProfile) {
        if (!learnerProfile.prefs || typeof learnerProfile.prefs !== 'object') learnerProfile.prefs = {};
        learnerProfile.prefs.starter_dismissed = true;
      }
    } catch (e) {}
  }
  function closeStarterModal(refocus) {
    var ov = $id('starterModal');
    var last = starterState.lastFocus;
    starterState.lastFocus = null;
    starterState.opened = false;
    starterState.busy = false;
    if (ov && ov.parentNode) ov.parentNode.removeChild(ov);
    if (refocus) restoreFocus(last);
  }
  function starterAction(kind) {
    if (starterState.busy) return;
    var goalInp = $id('starterGoalInput');
    var goal = goalInp ? String(goalInp.value || '').replace(/\s+/g, ' ').trim().slice(0, 120) : '';
    starterState.busy = true;
    var ov = $id('starterModal');
    if (ov) {
      Array.prototype.forEach.call(ov.querySelectorAll('button'), function (b) { b.disabled = true; });
    }
    var goalStep = Promise.resolve(null);
    if (goal && origApiJson) {
      goalStep = origApiJson('/api/goal_spaces', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: goal })
      }).catch(function () { return null; });
    }
    goalStep.then(function () {
      if (!origApiJson) return null;
      return origApiJson('/api/profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ onboarded: true, prefs: { starter_dismissed: true } })
      }).catch(function () { return null; });
    }).then(function (profileRes) {
      if (profileRes && profileRes.ok && profileRes.data && profileRes.data.profile) {
        try { if (typeof applyProfileSnapshot === 'function') applyProfileSnapshot(profileRes.data, false); } catch (e) {}
      } else {
        try {
          if (typeof learnerProfile !== 'undefined' && learnerProfile) learnerProfile.onboarded = true;
        } catch (e) {}
      }
      markStarterDismissedLocal();
      starterState.busy = false;
      closeStarterModal(false);
      if (kind === 'sample') {
        openSampleLesson();
        setComposerText('Quiz me on what I just learned in the sample lesson.', false);
      } else if (kind === 'upload') {
        setComposerText(goal ? ('Help me understand my notes on ' + goal + '.') : 'Help me understand my notes.', true);
        safeToast('Attach your notes with the upload button, then send when ready.');
      } else {
        setComposerText(goal ? ('Ask me a question about ' + goal + ' to get started.') : 'Ask me a question about something I want to learn.', true);
      }
    }).catch(function () {
      starterState.busy = false;
      closeStarterModal(true);
    });
  }
  function skipStarter() {
    markStarterDismissedLocal();
    closeStarterModal(true);
    if (origApiJson) {
      origApiJson('/api/profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prefs: { starter_dismissed: true } })
      }).catch(function () {});
    }
  }
  function openStarterModal(force) {
    if ($id('starterModal')) { starterState.opened = true; return; }
    if (!force && starterDismissed()) return;
    starterState.opened = true;
    starterState.busy = false;
    starterState.lastFocus = document.activeElement && document.activeElement.focus ? document.activeElement : null;
    var ov = el('div', 'zfg-overlay zfg-starter');
    ov.id = 'starterModal';
    var panel = el('div', 'zfg-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'starterTitle');
    panel.tabIndex = -1;
    panel.appendChild(el('p', 'zfg-kicker', 'Starter guide'));
    var h = el('h2', 'zfg-title', 'What are you learning?');
    h.id = 'starterTitle';
    panel.appendChild(h);
    panel.appendChild(el('p', 'zfg-sub', 'One small start is enough. Pick a path and Zivo will prefill the composer so you stay in control of what is sent.'));
    var field = el('label', 'zfg-field', 'What are you learning?');
    field.setAttribute('for', 'starterGoalInput');
    var input = el('input', 'zfg-input');
    input.id = 'starterGoalInput';
    input.type = 'text';
    input.maxLength = 120;
    input.autocomplete = 'off';
    input.placeholder = 'For example: photosynthesis, Spanish verbs, Python loops';
    field.appendChild(input);
    panel.appendChild(field);
    var actions = el('div', 'zfg-actions');
    actions.appendChild(makeButton('Ask a question', 'zfg-btn is-primary', function () { starterAction('ask'); }, 'starterAskBtn'));
    actions.appendChild(makeButton('Upload notes', 'zfg-btn', function () { starterAction('upload'); }, 'starterUploadBtn'));
    actions.appendChild(makeButton('Try a 2-minute sample lesson', 'zfg-btn', function () { starterAction('sample'); }, 'starterSampleBtn'));
    panel.appendChild(actions);
    var foot = el('div', 'zfg-actions');
    foot.appendChild(makeButton('Skip for now', 'zfg-btn', skipStarter, 'starterSkipBtn'));
    panel.appendChild(foot);
    ov.appendChild(panel);
    ov.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); skipStarter(); return; }
      trapTab(panel, e);
    });
    ov.addEventListener('pointerdown', function (e) {
      if (e.target === ov) skipStarter();
    });
    document.body.appendChild(ov);
    try { input.focus({ preventScroll: true }); } catch (e) {}
  }
  function maybeShowStarter() {
    try {
      if (starterState.opened || $id('starterModal')) return;
      if (typeof learnerProfileLoaded === 'undefined' || !learnerProfileLoaded) return;
      if (typeof historyLoaded === 'undefined' || !historyLoaded) return;
      if (typeof learnerProfile === 'undefined' || !learnerProfile) return;
      if (learnerProfile.onboarded) return;
      if (typeof historySessions === 'undefined' || !Array.isArray(historySessions) || historySessions.length > 0) return;
      if (starterDismissed()) return;
      openStarterModal(false);
    } catch (e) {}
  }

  /* -- Bundled two-minute sample lesson ---------------------------------- */
  var SAMPLE_LESSON = {
    kicker: '2 minute sample lesson',
    title: 'Why does ice float on water?',
    concept: 'Most substances get denser when they freeze. Water is different: when it freezes, its molecules line up into an open crystal lattice with extra empty space. The same mass takes up more volume, so ice is less dense than liquid water and floats.',
    flow: [
      { title: 'Observe', detail: 'Drop an ice cube in a glass of water. Part of the cube floats above the surface.' },
      { title: 'Compare density', detail: 'Density is mass divided by volume. A floating cube must be less dense than the liquid water around it.' },
      { title: 'Look at the molecules', detail: 'Liquid water molecules pack closely and slide past each other. In ice, hydrogen bonds hold them in a fixed open lattice.' },
      { title: 'Connect it', detail: 'The open lattice gives ice a larger volume for the same mass. Less dense objects float in denser liquids.' }
    ],
    check: {
      question: 'Why does ice float on liquid water?',
      options: [
        'Ice has trapped air bubbles inside it.',
        'Ice crystals form an open lattice that is less dense than liquid water.',
        'Cold always makes a substance lighter.',
        'Liquid water pushes ice upward with extra pressure.'
      ],
      answer: 1,
      explanation: 'Ice is less dense because its molecules form an open hydrogen-bonded lattice that takes up more volume than the same mass of liquid water.'
    }
  };
  var sampleState = { lastFocus: null };
  function closeSampleLesson(refocus) {
    var ov = $id('zfgSampleModal');
    var last = sampleState.lastFocus;
    sampleState.lastFocus = null;
    if (ov && ov.parentNode) ov.parentNode.removeChild(ov);
    if (refocus) restoreFocus(last);
  }
  function openSampleLesson() {
    if ($id('zfgSampleModal')) return;
    sampleState.lastFocus = document.activeElement && document.activeElement.focus ? document.activeElement : null;
    var ov = el('div', 'zfg-overlay zfg-sample');
    ov.id = 'zfgSampleModal';
    var panel = el('div', 'zfg-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'zfgSampleTitle');
    panel.tabIndex = -1;
    panel.appendChild(el('p', 'zfg-kicker', SAMPLE_LESSON.kicker));
    var h = el('h2', 'zfg-title', SAMPLE_LESSON.title);
    h.id = 'zfgSampleTitle';
    panel.appendChild(h);
    panel.appendChild(el('p', 'zfg-sub', 'A bundled lesson. No chat message is sent and no network request is needed.'));
    panel.appendChild(el('p', 'zfg-sub', SAMPLE_LESSON.concept));
    var ol = el('ol', 'zfg-sample-flow');
    SAMPLE_LESSON.flow.forEach(function (step, idx) {
      var li = el('li', 'zfg-sample-step');
      li.appendChild(el('span', 'zfg-step-num', String(idx + 1)));
      var main = el('div', 'zfg-step-main');
      main.appendChild(el('b', 'zfg-step-title', step.title));
      main.appendChild(el('span', 'zfg-step-detail', step.detail));
      li.appendChild(main);
      ol.appendChild(li);
    });
    panel.appendChild(ol);
    var check = el('div', 'zfg-check');
    check.appendChild(el('p', 'zfg-check-q', SAMPLE_LESSON.check.question));
    var opts = el('div', 'zfg-check-opts');
    var feedback = el('p', 'zfg-check-feedback', '');
    feedback.setAttribute('role', 'status');
    feedback.setAttribute('aria-live', 'polite');
    SAMPLE_LESSON.check.options.forEach(function (text, idx) {
      var b = el('button', 'zfg-check-opt', text);
      b.type = 'button';
      b.addEventListener('click', function () {
        var buttons = Array.prototype.slice.call(opts.querySelectorAll('button'));
        buttons.forEach(function (btn, i) {
          btn.disabled = true;
          if (i === SAMPLE_LESSON.check.answer) btn.classList.add('is-correct');
          else if (i === idx) btn.classList.add('is-wrong');
        });
        feedback.textContent = (idx === SAMPLE_LESSON.check.answer ? 'Correct. ' : 'Not quite. ') + SAMPLE_LESSON.check.explanation;
      });
      opts.appendChild(b);
    });
    check.appendChild(opts);
    check.appendChild(feedback);
    panel.appendChild(check);
    var actions = el('div', 'zfg-actions');
    actions.appendChild(makeButton('Close', 'zfg-btn is-primary', function () { closeSampleLesson(true); }, 'zfgSampleCloseBtn'));
    panel.appendChild(actions);
    ov.appendChild(panel);
    ov.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeSampleLesson(true); return; }
      trapTab(panel, e);
    });
    ov.addEventListener('pointerdown', function (e) {
      if (e.target === ov) closeSampleLesson(true);
    });
    document.body.appendChild(ov);
    try { panel.focus({ preventScroll: true }); } catch (e) {}
  }
  function injectHelpButtons() {
    // The simple shell has no starter or sample overlays in Help.
    return;
    /* eslint-disable no-unreachable */
    try {
      if (!document.body || document.body.dataset.page !== 'help') return;
      var host = $id('pageHelp');
      if (!host || $id('zfgHelpActions')) return;
      var row = el('div', 'zfg-help-actions');
      row.id = 'zfgHelpActions';
      row.appendChild(makeButton('Replay sample lesson', 'zfg-btn', openSampleLesson, 'zfgHelpSampleBtn'));
      row.appendChild(makeButton('Starter guide', 'zfg-btn', function () { openStarterModal(true); }, 'zfgHelpStarterBtn'));
      var head = host.querySelector('.page-head');
      if (head && head.parentNode) head.parentNode.insertBefore(row, head.nextSibling);
      else host.insertBefore(row, host.firstChild);
    } catch (e) {}
  }

  /* -- Boot ?q= prefill --------------------------------------------------- */
  function applyQueryPrefill() {
    try {
      var u = new URL(location.href);
      var raw = u.searchParams.get('q');
      if (raw === null) return;
      var shouldGo = true;
      var clean = String(raw).replace(/[\x00-\x1f\x7f]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 500);
      var inp = $id('input');
      if (clean && inp) {
        inp.value = clean;
        try { inp.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
        try { inp.focus({ preventScroll: true }); } catch (e) {}
      }
      u.searchParams.delete('q');
      u.searchParams.delete('go');
      var nextUrl = u.pathname + (u.search || '') + (u.hash || '');
      try { history.replaceState(history.state, '', nextUrl); } catch (e) { try { history.replaceState(null, '', nextUrl); } catch (e2) {} }
      if (clean && inp && shouldGo && !window.__zsPrefillSubmitted) {
        window.__zsPrefillSubmitted = true;
        var tries = 0;
        var kick = function () {
          tries += 1;
          if (!inp.isConnected) return;
          if (typeof window.submitFromInput === 'function' && inp.value.trim()) {
            if (typeof window.updateSend === 'function') { try { window.updateSend(); } catch (e) {} }
            try { window.submitFromInput(); } catch (e) {}
            return;
          }
          if (tries < 45) setTimeout(kick, 100);
          else window.__zsPrefillSubmitted = false;
        };
        setTimeout(kick, 180);
      }
    } catch (e) {}
  }

  /* -- Weekly review history, follow-through and report extras ----------- */
  var zfgCache = {
    weeklyHistory: {}, weeklyHistoryTs: {}, weeklyHistoryLoading: {},
    weeklyExtras: {}, weeklyExtrasTs: {}, weeklyExtrasLoading: {},
    reportExtras: {}, reportExtrasTs: {}, reportExtrasLoading: {},
    snoozed: {}, queuePausedUntil: 0
  };
  var CONFIDENCE_WORDS = ['Not yet', 'Shaky', 'Getting there', 'Solid', 'Confident'];
  function currentWeeklyGid() {
    try {
      if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.weeklyGoalId) return String(progressExtras.weeklyGoalId);
    } catch (e) {}
    return '';
  }
  function ensureWeeklyHistory(gid) {
    var key = gid || '';
    if (zfgCache.weeklyHistoryLoading[key] || !origApiJson) return;
    if (zfgCache.weeklyHistory[key] && (Date.now() - (zfgCache.weeklyHistoryTs[key] || 0) < 10000)) return;
    zfgCache.weeklyHistoryLoading[key] = true;
    var url = '/api/weekly_review/history?limit=12' + (key ? '&goal_space_id=' + encodeURIComponent(key) : '');
    origApiJson(url).then(function (res) {
      zfgCache.weeklyHistory[key] = (res && res.ok && res.data && res.data.ok) ? res.data : { ok: false, reviews: [], weeks: [] };
      zfgCache.weeklyHistoryTs[key] = Date.now();
    }).catch(function () {
      zfgCache.weeklyHistory[key] = { ok: false, reviews: [], weeks: [] };
    }).then(function () {
      zfgCache.weeklyHistoryLoading[key] = false;
      paintWeeklyHistory();
    });
  }
  function ensureWeeklyExtras(gid) {
    var key = gid || '';
    if (zfgCache.weeklyExtrasLoading[key] || !origApiJson) return;
    if (zfgCache.weeklyExtras[key] && (Date.now() - (zfgCache.weeklyExtrasTs[key] || 0) < 10000)) return;
    zfgCache.weeklyExtrasLoading[key] = true;
    var url = '/api/weekly_review/extras' + (key ? '?goal_space_id=' + encodeURIComponent(key) : '');
    origApiJson(url).then(function (res) {
      zfgCache.weeklyExtras[key] = (res && res.ok && res.data && res.data.ok) ? res.data : { ok: false };
      zfgCache.weeklyExtrasTs[key] = Date.now();
      if (res && res.ok && res.data && res.data.ok && res.data.history && res.data.history.ok) {
        zfgCache.weeklyHistory[key] = res.data.history;
        zfgCache.weeklyHistoryTs[key] = Date.now();
      }
    }).catch(function () {
      zfgCache.weeklyExtras[key] = { ok: false };
    }).then(function () {
      zfgCache.weeklyExtrasLoading[key] = false;
      paintWeeklyExtras();
      paintWeeklyHistory();
    });
  }
  function paintWeeklyExtras() {
    var host = $id('zfgWeeklyExtras');
    if (!host) return;
    host.textContent = '';
    var gid = currentWeeklyGid();
    var d = zfgCache.weeklyExtras[gid];
    if (!d) {
      host.appendChild(el('p', 'zfg-muted', "Loading this week's follow-through..."));
      return;
    }
    if (!d.ok) return;
    var ft = d.followthrough || {};
    host.appendChild(el('div', 'zfg-subhead', "This week's follow-through"));
    var chips = el('div', 'zfg-chips');
    function addChip(label, value, id) {
      var c = el('span', 'zfg-chip');
      if (id) c.id = id;
      c.appendChild(document.createTextNode(label + ': '));
      c.appendChild(el('b', '', value));
      chips.appendChild(c);
    }
    var fMin = Number(ft.focus_minutes || 0);
    var fSes = Number(ft.focus_sessions || 0);
    addChip('Focus', fMin + ' min (' + fSes + (fSes === 1 ? ' session' : ' sessions') + ')', 'zfgWeekFocus');
    addChip('Plan', Number(ft.plan_done || 0) + ' of ' + Number(ft.plan_total || 0) + ' done', 'zfgWeekPlan');
    var threeText = Number(ft.three_total || 0)
      ? (Number(ft.three_done || 0) + ' of ' + Number(ft.three_total) + (ft.three_pct != null ? ' (' + ft.three_pct + '%)' : ''))
      : 'No ticks yet';
    addChip("Today's Three", threeText, 'zfgWeekThree');
    host.appendChild(chips);
  }
  function paintWeeklyHistory() {
    var host = $id('zfgWeeklyHistory');
    if (!host) return;
    host.textContent = '';
    var gid = currentWeeklyGid();
    var d = zfgCache.weeklyHistory[gid];
    host.appendChild(el('div', 'zfg-subhead', 'Past weekly reviews'));
    if (!d) {
      host.appendChild(el('p', 'zfg-muted', 'Loading weekly review history...'));
      return;
    }
    if (!d.ok) {
      host.appendChild(el('p', 'zfg-muted', 'Weekly review history is unavailable right now.'));
      return;
    }
    var reviews = Array.isArray(d.reviews) ? d.reviews : [];
    if (!reviews.length) {
      host.appendChild(el('p', 'zfg-muted', 'No saved weekly reviews yet. Your first review will appear here.'));
      return;
    }
    var goalNames = {};
    try {
      if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.weekly && Array.isArray(progressExtras.weekly.goal_spaces)) {
        progressExtras.weekly.goal_spaces.forEach(function (g) { if (g && g.id != null) goalNames[String(g.id)] = g.name || ''; });
      }
    } catch (e) {}
    var ul = el('ul', 'zfg-history-list');
    reviews.slice(0, 12).forEach(function (r) {
      if (!r) return;
      var li = el('li', 'zfg-history-item');
      li.appendChild(el('b', '', 'Week of ' + (r.week_start || '')));
      var bits = [];
      var conf = Number(r.confidence || 0);
      if (conf >= 1 && conf <= 5) bits.push('Felt: ' + CONFIDENCE_WORDS[conf - 1]);
      var gidVal = r.goal_space_id != null ? String(r.goal_space_id) : '';
      if (gidVal && goalNames[gidVal]) bits.push(goalNames[gidVal]);
      else if (gidVal) bits.push('Goal space ' + gidVal);
      if (r.plan_summary && r.plan_summary.item_count != null) bits.push(Number(r.plan_summary.item_count) + ' plan blocks');
      if (bits.length) li.appendChild(el('div', 'zfg-muted', bits.join(' / ')));
      var refl = String(r.reflection || '').trim();
      if (refl) li.appendChild(el('div', 'zfg-muted', 'Note: ' + refl.slice(0, 220)));
      ul.appendChild(li);
    });
    host.appendChild(ul);
  }
  function ensureReportExtras(days) {
    var key = String(days);
    if (zfgCache.reportExtrasLoading[key] || !origApiJson) return;
    if (zfgCache.reportExtras[key] && (Date.now() - (zfgCache.reportExtrasTs[key] || 0) < 10000)) return;
    zfgCache.reportExtrasLoading[key] = true;
    origApiJson('/api/report/extras?days=' + encodeURIComponent(key)).then(function (res) {
      zfgCache.reportExtras[key] = (res && res.ok && res.data && res.data.ok) ? res.data : { ok: false };
      zfgCache.reportExtrasTs[key] = Date.now();
    }).catch(function () {
      zfgCache.reportExtras[key] = { ok: false };
    }).then(function () {
      zfgCache.reportExtrasLoading[key] = false;
      paintReportExtras();
    });
  }
  function paintReportExtras() {
    var host = $id('zfgReportExtras');
    if (!host) return;
    host.textContent = '';
    var days = '7';
    try { if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.reportDays) days = String(progressExtras.reportDays); } catch (e) {}
    var d = zfgCache.reportExtras[days];
    if (!d) {
      host.appendChild(el('p', 'zfg-muted', 'Loading focus and plan follow-through...'));
      return;
    }
    if (!d.ok) return;
    var t = d.totals || {};
    host.appendChild(el('div', 'zfg-subhead', 'Follow-through'));
    var chips = el('div', 'zfg-chips');
    function addChip(label, value, id) {
      var c = el('span', 'zfg-chip');
      if (id) c.id = id;
      c.appendChild(document.createTextNode(label + ': '));
      c.appendChild(el('b', '', value));
      chips.appendChild(c);
    }
    addChip('Focus', Number(t.focus_minutes || 0) + ' min / ' + Number(t.focus_sessions || 0) + (Number(t.focus_sessions) === 1 ? ' session' : ' sessions'), 'zfgReportFocus');
    var planText = Number(t.plan_done || 0) + ' of ' + Number(t.plan_due || 0) + ' done';
    if (t.plan_pct != null) planText += ' (' + t.plan_pct + '%)';
    addChip('Plan', planText, 'zfgReportPlan');
    var threeText = Number(t.three_total || 0)
      ? (Number(t.three_done || 0) + ' of ' + Number(t.three_total) + (t.three_pct != null ? ' (' + t.three_pct + '%)' : ''))
      : 'No ticks yet';
    addChip("Today's Three", threeText, 'zfgReportThree');
    host.appendChild(chips);
  }

  /* -- Today recap loose ends and pause reviews -------------------------- */
  function isRecapLoose(item) {
    return !!(item && typeof item === 'object' && (item.kind === 'recap_loose_end' || (item.recap_id !== undefined && item.recap_id !== null && item.recap_id !== '')));
  }
  function collectRecapItems(digest) {
    if (!digest || typeof digest !== 'object') return [];
    var seen = {};
    var out = [];
    function push(item) {
      if (!isRecapLoose(item)) return;
      var key = String(item.recap_id != null ? item.recap_id : '') + '|' + String(item.text || item.prompt_preview || '').trim().toLowerCase();
      if (seen[key]) return;
      seen[key] = true;
      out.push(item);
    }
    if (Array.isArray(digest.recap_loose_ends)) digest.recap_loose_ends.forEach(push);
    if (Array.isArray(digest.loose_ends)) digest.loose_ends.forEach(push);
    return out.slice(0, 6);
  }
  function hideRecapLoose(digest) {
    if (!digest || !Array.isArray(digest.loose_ends)) return null;
    var saved = digest.loose_ends;
    var rest = saved.filter(function (item) { return !isRecapLoose(item); });
    if (rest.length === saved.length) return null;
    digest.loose_ends = rest;
    return saved;
  }
  function buildRecapSection(items) {
    var box = el('div', 'zfg-recap-ends');
    box.id = 'zfgRecapLooseEnds';
    box.appendChild(el('div', 'zfg-subhead', 'From your recaps'));
    var ul = el('ul', 'today-list');
    items.forEach(function (e) {
      var li = el('li', 'pr-row');
      var main = el('div', 'pr-row-main');
      main.appendChild(el('b', '', String(e.text || e.prompt_preview || 'Recap follow-up').slice(0, 140)));
      main.appendChild(el('span', 'pr-row-meta', String(e.session_title || e.title || 'Session recap')));
      var side = el('div', 'pr-row-side');
      var open = makeButton('Open recap', 'zfg-btn', function () {
        if (e.recap_id !== undefined && e.recap_id !== null && e.recap_id !== '') zfgOpenRecap(e.recap_id);
        else if (e.session_id) {
          try { if (typeof openHistorySession === 'function') openHistorySession(e.session_id, { highlightMessageId: e.message_id }); } catch (err) {}
        }
      });
      open.setAttribute('aria-label', 'Open recap: ' + String(e.session_title || e.title || 'Session recap'));
      side.appendChild(open);
      li.appendChild(main);
      li.appendChild(side);
      ul.appendChild(li);
    });
    box.appendChild(ul);
    return box;
  }
  function zfgOpenRecap(recapId) {
    if (recapId === undefined || recapId === null || recapId === '') return;
    nav('speaking');
    if (!origApiJson) return;
    origApiJson('/api/recaps').then(function (res) {
      if (!res || !res.ok || !res.data || !res.data.ok) { safeToast('That recap is unavailable right now.'); return; }
      var list = Array.isArray(res.data.recaps) ? res.data.recaps : [];
      var found = null;
      for (var i = 0; i < list.length; i++) {
        if (list[i] && String(list[i].id) === String(recapId)) { found = list[i]; break; }
      }
      if (!found) { safeToast('That recap was not found.'); return; }
      try {
        if (typeof voiceLabState !== 'undefined' && voiceLabState) {
          voiceLabState.recaps = list;
          voiceLabState.recapResult = found;
        }
      } catch (e) {}
      try {
        if (document.body && document.body.dataset.page === 'speaking' && typeof renderSpeakingPage === 'function') renderSpeakingPage();
      } catch (e) {}
      try {
        var host = $id('pageSpeaking');
        if (host && typeof host.scrollIntoView === 'function') host.scrollIntoView({ block: 'start' });
      } catch (e) {}
    }).catch(function () { safeToast('That recap is unavailable right now.'); });
  }
  function hasActivePause() {
    var nowMs = Date.now();
    if (zfgCache.queuePausedUntil > nowMs) return true;
    var keys = Object.keys(zfgCache.snoozed);
    for (var i = 0; i < keys.length; i++) if (zfgCache.snoozed[keys[i]] > nowMs) return true;
    return false;
  }
  function zfgRefreshAfterReviewChange() {
    try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e) {}
    try {
      if (document.body && document.body.dataset.page === 'progress' && typeof loadProgressExtras === 'function') loadProgressExtras();
    } catch (e) {}
    try {
      if (document.body && document.body.dataset.page === 'today' && typeof loadTodayPage === 'function') loadTodayPage(true);
    } catch (e) {}
  }
  function zfgSnooze(payload, onDone) {
    if (!origApiJson) return Promise.resolve(null);
    return origApiJson('/api/review/snooze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    }).then(function (res) {
      if (!res || !res.ok || !res.data || !res.data.ok) {
        safeToast(apiErrLike(res, 'Could not pause that review.'));
        return res;
      }
      var days = Number(res.data.days || payload.days || 1);
      var until = Date.now() + days * 86400000;
      if (res.data.queue) zfgCache.queuePausedUntil = until;
      else if (res.data.item_id != null) zfgCache.snoozed[String(res.data.item_id)] = until;
      else if (payload && payload.item_id != null) zfgCache.snoozed[String(payload.item_id)] = until;
      if (res.data.summary) {
        try { if (typeof updateReviewBadgeFromSummary === 'function') updateReviewBadgeFromSummary(res.data.summary); } catch (e) {}
      }
      var n = Number(res.data.updated || 0);
      if (res.data.queue) safeToast(n + (n === 1 ? ' due review paused' : ' due reviews paused'));
      else safeToast('Review item paused');
      if (typeof onDone === 'function') { try { onDone(res.data); } catch (e) {} }
      zfgRefreshAfterReviewChange();
      return res;
    }).catch(function () {
      safeToast('Could not pause that review.');
      return null;
    });
  }
  function zfgPauseQueue(days) {
    zfgSnooze({ days: days, queue: true }, function () {
      try {
        if (typeof reviewState !== 'undefined' && reviewState && typeof reviewOverlayOpen === 'function' && reviewOverlayOpen() && typeof loadReviewQueue === 'function') {
          loadReviewQueue(reviewState.mode || 'due');
        }
      } catch (e) {}
    });
  }
  function resumeReviews() {
    if (!origApiJson) return;
    origApiJson('/api/review/unsnooze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queue: true })
    }).then(function (res) {
      if (!res || !res.ok || !res.data || !res.data.ok) {
        safeToast(apiErrLike(res, 'Could not resume paused reviews.'));
        return;
      }
      zfgCache.snoozed = {};
      zfgCache.queuePausedUntil = 0;
      if (res.data.summary) {
        try { if (typeof updateReviewBadgeFromSummary === 'function') updateReviewBadgeFromSummary(res.data.summary); } catch (e) {}
      }
      safeToast('Paused reviews resumed');
      try {
        if (typeof reviewState !== 'undefined' && reviewState && typeof reviewOverlayOpen === 'function' && reviewOverlayOpen() && typeof loadReviewQueue === 'function') {
          loadReviewQueue(reviewState.mode || 'due');
        }
      } catch (e) {}
      try {
        if (document.body && document.body.dataset.page === 'review' && typeof loadReviewPage === 'function') loadReviewPage(true);
      } catch (e) {}
      zfgRefreshAfterReviewChange();
    }).catch(function () { safeToast('Could not resume paused reviews.'); });
  }
  function buildReviewPauseRow(prefix) {
    var row = el('div', 'zfg-pause-row');
    row.id = (prefix || 'zfg') + 'PauseRow';
    row.appendChild(el('span', 'zfg-muted', 'Due reviews:'));
    row.appendChild(makeButton('Pause 1 day', 'zfg-btn', function () { zfgPauseQueue(1); }, (prefix || 'zfg') + 'Pause1'));
    row.appendChild(makeButton('Pause 3 days', 'zfg-btn', function () { zfgPauseQueue(3); }, (prefix || 'zfg') + 'Pause3'));
    if (hasActivePause()) {
      row.appendChild(makeButton('Resume paused reviews', 'zfg-btn', resumeReviews, (prefix || 'zfg') + 'Resume'));
    }
    return row;
  }

  /* -- Pacing chip during long or late focus sessions -------------------- */
  var pacingState = { lastCheck: 0 };
  function focusOverlayVisible() {
    var ov = $id('focusOverlay');
    return !!(ov && !ov.hidden);
  }
  function removePacingChip() {
    var chip = $id('zfgPacingChip');
    if (chip && chip.parentNode) chip.parentNode.removeChild(chip);
  }
  function pacingDismissed() { return sessionGet('zivo-pacing-dismissed') === '1'; }
  function dismissPacingChip() {
    sessionSet('zivo-pacing-dismissed', '1');
    removePacingChip();
  }
  function currentFocusSession() {
    try {
      if (typeof focusState !== 'undefined' && focusState && focusState.session && !focusState.debrief) return focusState.session;
    } catch (e) {}
    try {
      if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.activeFocus) return progressExtras.activeFocus;
    } catch (e) {}
    return null;
  }
  function maybePacingChip() {
    try {
      if (!focusOverlayVisible() || pacingDismissed()) { removePacingChip(); return; }
      var ses = currentFocusSession();
      if (!ses) { removePacingChip(); return; }
      var started = Date.parse(ses.started_at || '');
      var elapsedMin = isFinite(started) ? ((Date.now() - started) / 60000) : 0;
      var late = new Date().getHours() >= 23;
      if (!(elapsedMin > 60 || late)) { removePacingChip(); return; }
      if ($id('zfgPacingChip')) return;
      var chip = el('div', 'zfg-pacing-chip');
      chip.id = 'zfgPacingChip';
      chip.setAttribute('role', 'status');
      chip.setAttribute('aria-live', 'polite');
      chip.appendChild(el('span', 'zfg-pacing-text', elapsedMin > 60
        ? 'You have been focusing for over an hour. A short break can help.'
        : 'It is late. A short break or some rest can help.'));
      chip.appendChild(makeButton('Take a 5 minute break', 'zfg-btn', function () {
        dismissPacingChip();
        try {
          if (typeof endFocusSprint === 'function') endFocusSprint();
          else if (typeof closeFocusOverlay === 'function') closeFocusOverlay(true);
        } catch (e) {}
      }, 'zfgPacingBreak'));
      chip.appendChild(makeButton('Keep going', 'zfg-btn', dismissPacingChip, 'zfgPacingKeep'));
      document.body.appendChild(chip);
    } catch (e) {}
  }

  /* -- Wrap existing renderers and boot helpers -------------------------- */
  function wrap(name, after) {
    var orig = window[name];
    if (typeof orig !== 'function') return false;
    window[name] = function () {
      var result = orig.apply(this, arguments);
      if (typeof after === 'function') { try { after(result); } catch (e) {} }
      return result;
    };
    return true;
  }
  wrap('applyProfileSnapshot', function () { maybeShowStarter(); });
  wrap('renderHistoryList', function () { maybeShowStarter(); });
  wrap('loadLearnerProfile', function () { maybeShowStarter(); });
  wrap('loadHistorySessions', function () { maybeShowStarter(); });

  wrap('renderHelpPage', function () { injectHelpButtons(); });

  // renderWeeklyReviewCard needs the returned card, so wrap explicitly.
  (function () {
    var orig = window.renderWeeklyReviewCard;
    if (typeof orig !== 'function') return;
    window.renderWeeklyReviewCard = function () {
      var card = orig.apply(this, arguments);
      try {
        var hasWeekly = false;
        try { hasWeekly = !!(typeof progressExtras !== 'undefined' && progressExtras && progressExtras.weekly); } catch (e) {}
        if (!card || !hasWeekly) return card;
        if (!$id('zfgWeeklyExtras')) {
          var extras = el('div', 'zfg-extras');
          extras.id = 'zfgWeeklyExtras';
          card.appendChild(extras);
        }
        if (!$id('zfgWeeklyHistory')) {
          var hist = el('div', 'zfg-history');
          hist.id = 'zfgWeeklyHistory';
          card.appendChild(hist);
        }
        var gid = currentWeeklyGid();
        ensureWeeklyExtras(gid);
        ensureWeeklyHistory(gid);
        paintWeeklyExtras();
        paintWeeklyHistory();
        // The card is built detached and inserted by renderProgressPage(); paint again
        // once it is attached so cached extras and history are not lost.
        setTimeout(function () { paintWeeklyExtras(); paintWeeklyHistory(); }, 0);
      } catch (e) {}
      return card;
    };
  })();
  (function () {
    var orig = window.renderReportCard;
    if (typeof orig !== 'function') return;
    window.renderReportCard = function () {
      var card = orig.apply(this, arguments);
      try {
        if (!card) return card;
        var host = $id('zfgReportExtras');
        if (!host || !card.contains(host)) {
          host = el('div', 'zfg-extras');
          host.id = 'zfgReportExtras';
          card.appendChild(host);
        }
        var days = 7;
        try { if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.reportDays) days = progressExtras.reportDays; } catch (e) {}
        ensureReportExtras(days);
        paintReportExtras();
        setTimeout(paintReportExtras, 0);
      } catch (e) {}
      return card;
    };
  })();
  (function () {
    var orig = window.renderTodayCard;
    if (typeof orig !== 'function') return;
    window.renderTodayCard = function () {
      var digest = null;
      try { if (typeof progressExtras !== 'undefined' && progressExtras) digest = progressExtras.digest; } catch (e) {}
      var saved = hideRecapLoose(digest);
      var card;
      try {
        card = orig.apply(this, arguments);
      } finally {
        if (digest && saved) digest.loose_ends = saved;
      }
      try {
        if (!card || !digest) return card;
        var recap = collectRecapItems(digest);
        if (recap.length) {
          Array.prototype.forEach.call(card.querySelectorAll('.today-empty'), function (n) {
            if (/^No loose ends today/.test(String(n.textContent || ''))) {
              if (n.parentNode) n.parentNode.removeChild(n);
            }
          });
          card.appendChild(buildRecapSection(recap));
        }
        if (!$id('todayCardPauseRow')) card.appendChild(buildReviewPauseRow('todayCard'));
      } catch (e) {}
      return card;
    };
  })();
  (function () {
    var orig = window.renderTodayPage;
    if (typeof orig !== 'function') return;
    window.renderTodayPage = function () {
      var digest = null;
      try {
        if (typeof todayPageState !== 'undefined' && todayPageState && todayPageState.data) digest = todayPageState.data.digest;
      } catch (e) {}
      var saved = hideRecapLoose(digest);
      try {
        orig.apply(this, arguments);
      } finally {
        if (digest && saved) digest.loose_ends = saved;
      }
      try {
        if (!document.body || document.body.dataset.page !== 'today' || !digest) return;
        var host = $id('pageToday');
        if (!host) return;
        var recap = collectRecapItems(digest);
        if (recap.length) host.appendChild(buildRecapSection(recap));
        if (!$id('todayPagePauseRow')) {
          var row = buildReviewPauseRow('todayPage');
          host.appendChild(row);
        }
      } catch (e) {}
    };
  })();
  wrap('renderReviewPage', function () {
    try {
      if (!document.body || document.body.dataset.page !== 'review') return;
      var host = $id('pageReview');
      if (!host || $id('reviewPagePauseRow')) return;
      var row = buildReviewPauseRow('reviewPage');
      var grid = host.querySelector('.ui-grid');
      if (grid && grid.parentNode === host) host.insertBefore(row, grid);
      else host.appendChild(row);
    } catch (e) {}
  });
  (function () {
    var orig = window.reviewFetch;
    if (typeof orig !== 'function') return;
    window.reviewFetch = function (url, opts) {
      var p = orig.apply(this, arguments);
      if (typeof url !== 'string' || url.indexOf('/api/review?') !== 0) return p;
      return p.then(function (res) {
        try {
          if (res && res.ok && res.d && Array.isArray(res.d.items)) {
            var nowMs = Date.now();
            var m = /[?&]mode=([^&]+)/.exec(url);
            var mode = m ? decodeURIComponent(m[1]) : 'due';
            var filtered = res.d.items.filter(function (it) {
              if (!it) return false;
              var until = zfgCache.snoozed[String(it.id)];
              return !(until && until > nowMs);
            });
            if (mode !== 'all' && zfgCache.queuePausedUntil > nowMs) filtered = [];
            if (filtered.length !== res.d.items.length) res.d.items = filtered;
          }
        } catch (e) {}
        return res;
      });
    };
  })();
  (function () {
    var orig = window.renderReviewRoom;
    if (typeof orig !== 'function') return;
    window.renderReviewRoom = function (body) {
      var result = orig.apply(this, arguments);
      try {
        if (!body || typeof reviewState === 'undefined' || !reviewState) return result;
        var st = reviewState;
        if (st.loading || st.error) return result;
        var items = Array.isArray(st.items) ? st.items : [];
        var hasItem = !st.finished && items.length && st.index < items.length && items[st.index];
        if (hasItem) {
          var card = body.querySelector('.review-card');
          if (card) {
            var row = el('div', 'zfg-snooze-row');
            row.id = 'zfgSnoozeRow';
            var cur = items[st.index];
            row.appendChild(makeButton('Snooze 1 day', 'zfg-btn', function () {
              zfgSnooze({ days: 1, item_id: cur.id }, function () {
                try { if (typeof loadReviewQueue === 'function') loadReviewQueue(st.mode || 'due'); } catch (e) {}
              });
            }, 'zfgSnoozeOne'));
            row.appendChild(makeButton('Snooze 3 days', 'zfg-btn', function () {
              zfgSnooze({ days: 3, item_id: cur.id }, function () {
                try { if (typeof loadReviewQueue === 'function') loadReviewQueue(st.mode || 'due'); } catch (e) {}
              });
            }, 'zfgSnoozeThree'));
            row.appendChild(makeButton('Pause due reviews today', 'zfg-btn', function () {
              zfgPauseQueue(1);
            }, 'zfgSnoozeQueue'));
            card.appendChild(row);
          }
        }
        if (hasActivePause()) {
          var holder = body.querySelector('.review-empty') || body.querySelector('.review-complete') || body;
          if (holder && !holder.querySelector('#zfgResumeRow')) {
            var foot = el('div', 'zfg-review-foot');
            foot.id = 'zfgResumeRow';
            foot.appendChild(makeButton('Resume paused reviews', 'zfg-btn', resumeReviews, 'zfgResumeReviews'));
            holder.appendChild(foot);
          }
        }
      } catch (e) {}
      return result;
    };
  })();
  (function () {
    var orig = window.renderFocusOverlay;
    if (typeof orig !== 'function') return;
    window.renderFocusOverlay = function () {
      var result = orig.apply(this, arguments);
      try { pacingState.lastCheck = Date.now(); maybePacingChip(); } catch (e) {}
      return result;
    };
  })();
  (function () {
    var orig = window.updateFocusTicker;
    if (typeof orig !== 'function') return;
    window.updateFocusTicker = function () {
      var result = orig.apply(this, arguments);
      try {
        var nowMs = Date.now();
        if (nowMs - pacingState.lastCheck >= 2000) {
          pacingState.lastCheck = nowMs;
          maybePacingChip();
        }
      } catch (e) {}
      return result;
    };
  })();
  (function () {
    var orig = window.closeFocusOverlay;
    if (typeof orig !== 'function') return;
    window.closeFocusOverlay = function () {
      try { removePacingChip(); pacingState.lastCheck = 0; } catch (e) {}
      return orig.apply(this, arguments);
    };
  })();

  window.ZivoGrowth = {
    openStarter: function () { openStarterModal(true); },
    openSampleLesson: openSampleLesson,
    showQuotaBanner: showQuotaBanner,
    clearQuotaBanner: function () { zfgQuota.banner = null; renderQuotaBanner(); },
    openRecap: zfgOpenRecap,
    snooze: zfgSnooze,
    resumeReviews: resumeReviews,
    state: function () {
      return {
        quotaBanner: zfgQuota.banner,
        usage: zfgQuota.usage,
        snoozed: Object.assign({}, zfgCache.snoozed),
        queuePausedUntil: zfgCache.queuePausedUntil,
        starterOpen: !!$id('starterModal'),
        sampleOpen: !!$id('zfgSampleModal'),
        pacingVisible: !!$id('zfgPacingChip')
      };
    }
  };

  /* -- Boot hooks --------------------------------------------------------- */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      applyQueryPrefill();
      maybeShowStarter();
      injectHelpButtons();
      loadUsagePill();
    });
  } else {
    applyQueryPrefill();
    maybeShowStarter();
    injectHelpButtons();
    loadUsagePill();
  }
})();
