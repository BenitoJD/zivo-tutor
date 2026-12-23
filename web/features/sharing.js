/* Zivo sharing UI: report share links, note and diagram share links and quiz
   pack import / export. All CSS selectors use the zsh- prefix and flat solid
   fills with 1px rules. */
(function () {
  'use strict';
  if (window.__zivoSharingLoaded) return;
  window.__zivoSharingLoaded = true;

  var panelState = {
    open: false, mode: 'report', kind: '', itemId: null, title: '',
    lastFocus: null, seq: 0, creating: false, overlayBound: false
  };
  var lastPackImport = { msg: '', err: false };
  var scanTimer = 0;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function toastMsg(text) {
    try {
      if (typeof window.toast === 'function') { window.toast(text); return; }
    } catch (e) {}
  }

  function apiError(res, fallback) {
    var msg = res && res.data && res.data.error ? String(res.data.error) : '';
    return (msg || fallback || 'Something went wrong.').slice(0, 240);
  }

  function requestJson(url, opts) {
    opts = opts || {};
    opts.credentials = 'same-origin';
    opts.cache = 'no-store';
    if (typeof window.apiJson === 'function') {
      return window.apiJson(url, opts).then(function (res) {
        return { ok: !!(res && res.ok), status: (res && res.status) || 0, data: (res && res.data) || {} };
      }).catch(function (e) {
        return { ok: false, status: 0, data: { ok: false, error: (e && e.message) ? String(e.message) : 'Could not reach Zivo.' } };
      });
    }
    return fetch(url, opts).then(function (r) {
      return r.text().then(function (t) {
        var d = {};
        try { d = JSON.parse(t || '{}'); } catch (e) { d = {}; }
        return { ok: r.ok && !(d && d.ok === false), status: r.status, data: d || {} };
      });
    }).catch(function (e) {
      return { ok: false, status: 0, data: { ok: false, error: (e && e.message) ? String(e.message) : 'Could not reach Zivo.' } };
    });
  }

  function dateLabel(iso) {
    if (!iso) return 'No expiry';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 10);
    try { return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); }
    catch (e) { return String(iso).slice(0, 10); }
  }

  function plural(n, one, many) {
    n = Number(n) || 0;
    return n + ' ' + (n === 1 ? one : (many || one + 's'));
  }

  /* ── Styles ─────────────────────────────────────────────────────────── */
  function injectStyles() {
    if (document.getElementById('zshStyles')) return;
    var css = ''
      + '.zsh-overlay{position:fixed;inset:0;z-index:12000;background:rgba(8,10,14,.42);display:flex;align-items:flex-start;justify-content:center;padding:24px 12px;overflow:auto}'
      + '.zsh-overlay[hidden]{display:none}'
      + '.zsh-panel{width:min(580px,100%);background:#ffffff;color:#161616;border:1px solid #c9c6bd;border-radius:12px;padding:16px 18px 18px;font:inherit;line-height:1.45;outline:none}'
      + '.zsh-panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;border-bottom:1px solid #e3e0d8;padding-bottom:10px;margin-bottom:12px}'
      + '.zsh-panel-title{margin:0;font-size:17px;font-weight:750}'
      + '.zsh-panel-sub{margin:4px 0 0;font-size:12.5px;color:#5f6672}'
      + '.zsh-form{display:flex;flex-direction:column;gap:10px}'
      + '.zsh-row{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end}'
      + '.zsh-field{display:flex;flex-direction:column;gap:4px;min-width:140px;flex:1 1 140px}'
      + '.zsh-field-label{font-size:12px;font-weight:650;color:#4d5360}'
      + '.zsh-select,.zsh-input,.zsh-textarea,.zsh-pack-textarea{width:100%;border:1px solid #c9c6bd;border-radius:8px;background:#ffffff;color:#161616;padding:7px 9px;font:inherit;font-size:13.5px}'
      + '.zsh-textarea,.zsh-pack-textarea{min-height:96px;resize:vertical;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px}'
      + '.zsh-check{display:flex;align-items:center;gap:8px;font-size:13px;color:#30343c}'
      + '.zsh-check input{width:16px;height:16px}'
      + '.zsh-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}'
      + '.zsh-btn{border:1px solid #161616;background:#161616;color:#ffffff;border-radius:8px;padding:7px 13px;font:inherit;font-size:13px;font-weight:650;cursor:pointer}'
      + '.zsh-btn.secondary{background:#ffffff;color:#161616}'
      + '.zsh-btn.small{padding:4px 10px;font-size:12px}'
      + '.zsh-btn:disabled{opacity:.55;cursor:default}'
      + '.zsh-status{min-height:18px;margin:8px 0 0;font-size:12.5px;color:#2d5a2d}'
      + '.zsh-status.is-error{color:#9b2c2c}'
      + '.zsh-hint{font-size:12.5px;color:#5f6672;margin:4px 0}'
      + '.zsh-created{border:1px solid #c9c6bd;border-radius:10px;background:#f7f7f4;padding:10px 12px;margin-top:10px}'
      + '.zsh-created[hidden]{display:none}'
      + '.zsh-created-row{display:flex;gap:8px;margin-top:6px;flex-wrap:wrap}'
      + '.zsh-created-row .zsh-input{flex:1 1 220px;min-width:0;font-size:12.5px}'
      + '.zsh-list-head{margin:16px 0 6px;font-size:13px;font-weight:700;color:#30343c}'
      + '.zsh-link-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}'
      + '.zsh-link-row{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;border:1px solid #e3e0d8;border-radius:10px;background:#ffffff;padding:8px 10px}'
      + '.zsh-link-main{min-width:0}'
      + '.zsh-link-title{font-size:13px;font-weight:650;margin:0}'
      + '.zsh-link-meta{font-size:12px;color:#5f6672;margin:2px 0 0;word-break:break-word}'
      + '.zsh-pack-tools{width:100%}'
      + '.zsh-pack-tools .zsh-form{gap:8px}'
      + '.zsh-pack-status{margin-top:6px}'
      + '.zsh-pack-status.is-error{color:#9b2c2c}'
      + '.zsh-file{border:1px solid #c9c6bd;border-radius:8px;background:#ffffff;padding:5px 8px;font:inherit;font-size:12.5px;max-width:100%}'
      + 'html[data-theme="dark"] .zsh-panel{background:#17191d;color:#f1f1ee;border-color:#3a3f48}'
      + 'html[data-theme="dark"] .zsh-panel-head{border-color:#2c3038}'
      + 'html[data-theme="dark"] .zsh-panel-sub,html[data-theme="dark"] .zsh-hint,html[data-theme="dark"] .zsh-link-meta{color:#a9afb9}'
      + 'html[data-theme="dark"] .zsh-field-label,html[data-theme="dark"] .zsh-list-head,html[data-theme="dark"] .zsh-check{color:#d5d8df}'
      + 'html[data-theme="dark"] .zsh-select,html[data-theme="dark"] .zsh-input,html[data-theme="dark"] .zsh-textarea,html[data-theme="dark"] .zsh-pack-textarea,html[data-theme="dark"] .zsh-file{background:#111317;color:#f1f1ee;border-color:#3a3f48}'
      + 'html[data-theme="dark"] .zsh-btn{background:#f1f1ee;color:#161616;border-color:#f1f1ee}'
      + 'html[data-theme="dark"] .zsh-btn.secondary{background:#17191d;color:#f1f1ee;border-color:#5a616d}'
      + 'html[data-theme="dark"] .zsh-created{background:#111317;border-color:#3a3f48}'
      + 'html[data-theme="dark"] .zsh-link-row{background:#111317;border-color:#2c3038}'
      + 'html[data-theme="dark"] .zsh-status{color:#9bd49b}'
      + 'html[data-theme="dark"] .zsh-status.is-error{color:#f0a3a3}'
      + '@media(max-width:520px){.zsh-panel{padding:14px 12px 16px}.zsh-link-row{flex-direction:column}}';
    var style = document.createElement('style');
    style.id = 'zshStyles';
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  /* ── Panel shell ────────────────────────────────────────────────────── */
  function ensureOverlay() {
    if (document.getElementById('zshOverlay')) return;
    var overlay = el('div', 'zsh-overlay');
    overlay.id = 'zshOverlay';
    overlay.hidden = true;
    var panel = el('div', 'zsh-panel');
    panel.id = 'zshPanel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'zshPanelTitle');
    panel.tabIndex = -1;
    var head = el('div', 'zsh-panel-head');
    var titles = el('div', '');
    var h = el('h2', 'zsh-panel-title', 'Share');
    h.id = 'zshPanelTitle';
    var sub = el('p', 'zsh-panel-sub', 'Create read-only share links. Links can be revoked at any time.');
    sub.id = 'zshPanelSub';
    titles.append(h, sub);
    var closeBtn = el('button', 'zsh-btn secondary small', 'Close');
    closeBtn.type = 'button';
    closeBtn.id = 'zshPanelClose';
    closeBtn.setAttribute('aria-label', 'Close share panel');
    closeBtn.addEventListener('click', function () { closePanel(); });
    head.append(titles, closeBtn);
    var body = el('div', '');
    body.id = 'zshPanelBody';
    panel.append(head, body);
    overlay.appendChild(panel);
    overlay.addEventListener('click', function (e) { if (e.target === overlay) closePanel(); });
    overlay.addEventListener('keydown', onOverlayKey);
    (document.body || document.documentElement).appendChild(overlay);
    panelState.overlayBound = true;
  }

  function isFocusableVisible(n) {
    if (!n || n.disabled || n.hidden || n.getAttribute('aria-hidden') === 'true') return false;
    try {
      if (n.closest && n.closest('[hidden]')) return false;
    } catch (e) {}
    try {
      var cs = window.getComputedStyle ? window.getComputedStyle(n) : null;
      if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) return false;
    } catch (e) {}
    try {
      if (typeof n.getClientRects === 'function' && n.getClientRects().length === 0) return false;
    } catch (e) {}
    return true;
  }

  function getFocusable() {
    var panel = document.getElementById('zshPanel');
    if (!panel) return [];
    var nodes = panel.querySelectorAll('button, input, select, textarea, [href], [tabindex]:not([tabindex="-1"])');
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!isFocusableVisible(n)) continue;
      out.push(n);
    }
    return out;
  }

  function onOverlayKey(e) {
    if (!panelState.open) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
      closePanel();
      return;
    }
    if (e.key !== 'Tab') return;
    e.stopPropagation();
    var items = getFocusable();
    if (!items.length) { e.preventDefault(); return; }
    var panel = document.getElementById('zshPanel');
    var first = items[0], last = items[items.length - 1];
    if (e.shiftKey) {
      if (document.activeElement === first || document.activeElement === panel) { e.preventDefault(); last.focus(); }
    } else if (document.activeElement === last) {
      e.preventDefault(); first.focus();
    }
  }

  function closePanel() {
    var overlay = document.getElementById('zshOverlay');
    if (overlay) overlay.hidden = true;
    panelState.open = false;
    panelState.seq += 1;
    var prev = panelState.lastFocus;
    panelState.lastFocus = null;
    if (prev && typeof prev.focus === 'function' && prev.isConnected) {
      try { prev.focus({ preventScroll: true }); } catch (e) {}
    }
  }

  function setStatus(text, isErr) {
    var node = document.getElementById('zshPanelStatus');
    if (!node) return;
    node.textContent = text || '';
    node.className = 'zsh-status' + (isErr ? ' is-error' : '');
  }

  function buildSelect(id, options, selected) {
    var sel = document.createElement('select');
    sel.className = 'zsh-select';
    sel.id = id;
    options.forEach(function (opt) {
      var o = document.createElement('option');
      o.value = String(opt[0]);
      o.textContent = String(opt[1]);
      if (String(opt[0]) === String(selected)) o.selected = true;
      sel.appendChild(o);
    });
    return sel;
  }

  function field(labelText, control) {
    var wrap = el('div', 'zsh-field');
    var lbl = el('label', 'zsh-field-label', labelText);
    if (control.id) lbl.setAttribute('for', control.id);
    wrap.append(lbl, control);
    return wrap;
  }

  function checkbox(id, labelText, checked) {
    var wrap = el('label', 'zsh-check');
    var input = document.createElement('input');
    input.type = 'checkbox';
    input.id = id;
    input.checked = !!checked;
    wrap.append(input, document.createTextNode(labelText));
    return wrap;
  }

  function buildCreatedBox(kindLabel) {
    var box = el('div', 'zsh-created');
    box.id = 'zshCreatedBox';
    box.hidden = true;
    box.appendChild(el('div', 'zsh-field-label', 'New ' + kindLabel + ' link (copy it now)'));
    var row = el('div', 'zsh-created-row');
    var input = document.createElement('input');
    input.type = 'text';
    input.readOnly = true;
    input.id = 'zshCreatedLink';
    input.className = 'zsh-input';
    input.setAttribute('aria-label', 'New share link');
    var copyBtn = el('button', 'zsh-btn small', 'Copy link');
    copyBtn.type = 'button';
    copyBtn.id = 'zshCreatedCopy';
    copyBtn.addEventListener('click', function () {
      var val = String(input.value || '');
      if (!val) return;
      copyText(val);
    });
    row.append(input, copyBtn);
    box.appendChild(row);
    box.appendChild(el('p', 'zsh-hint', 'For safety Zivo stores only a hash of this link, so copy it now. Active links below show views and can be revoked.'));
    return box;
  }

  function showCreatedLink(url) {
    var box = document.getElementById('zshCreatedBox');
    var input = document.getElementById('zshCreatedLink');
    if (!box || !input) return;
    var abs = String(url || '');
    if (abs.charAt(0) === '/' && typeof location !== 'undefined' && location.origin) abs = location.origin + abs;
    input.value = abs;
    box.hidden = false;
    try { input.focus(); input.select(); } catch (e) {}
  }

  function copyText(text) {
    var value = String(text || '');
    if (!value) return;
    function fallbackPrompt() {
      try {
        window.prompt('Copy this share link:', value);
        setStatus('Copy the link from the prompt.', false);
      } catch (e) {
        setStatus('Could not copy automatically. Select the link and copy it.', true);
      }
    }
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        navigator.clipboard.writeText(value).then(function () {
          setStatus('Link copied to clipboard.', false);
        }).catch(function () { fallbackPrompt(); });
        return;
      }
    } catch (e) {}
    fallbackPrompt();
  }

  /* ── Share list rendering ───────────────────────────────────────────── */
  function refreshShareList() {
    var box = document.getElementById('zshShareList');
    if (!box || !panelState.open) return;
    var seq = ++panelState.seq;
    box.textContent = '';
    box.appendChild(el('p', 'zsh-hint', 'Loading active links...'));
    var url;
    if (panelState.mode === 'report') url = '/api/report/shares';
    else url = '/api/share?kind=' + encodeURIComponent(panelState.kind) + '&item_id=' + encodeURIComponent(String(panelState.itemId));
    requestJson(url, { method: 'GET' }).then(function (res) {
      if (seq !== panelState.seq || !panelState.open) return;
      box.textContent = '';
      if (!res.ok) {
        box.appendChild(el('p', 'zsh-hint', apiError(res, 'Could not load active links.')));
        return;
      }
      var shares = (res.data && Array.isArray(res.data.shares)) ? res.data.shares : [];
      if (!shares.length) {
        box.appendChild(el('p', 'zsh-hint', 'No active links yet.'));
        return;
      }
      var ul = el('ul', 'zsh-link-list');
      shares.forEach(function (s) {
        if (!s || s.id === undefined) return;
        var li = el('li', 'zsh-link-row');
        var main = el('div', 'zsh-link-main');
        if (panelState.mode === 'report') {
          var bits = [String(Number(s.days) || 30) + '-day report'];
          if (s.goal_space_id) bits.push('Goal space #' + String(s.goal_space_id));
          main.appendChild(el('p', 'zsh-link-title', bits.join(' · ')));
          var meta = 'Created ' + dateLabel(s.created_at) + ' · Expires ' + dateLabel(s.expires_at)
            + ' · ' + plural(s.view_count, 'view') + ' · ' + (s.redact_name ? 'name hidden' : 'name shown')
            + (s.include_reflection ? ' · reflection included' : '');
          main.appendChild(el('p', 'zsh-link-meta', meta));
        } else {
          main.appendChild(el('p', 'zsh-link-title', (s.kind === 'diagram' ? 'Diagram link' : 'Note link')));
          var meta2 = 'Created ' + dateLabel(s.created_at) + ' · Expires ' + dateLabel(s.expires_at)
            + ' · ' + plural(s.view_count, 'view');
          main.appendChild(el('p', 'zsh-link-meta', meta2));
        }
        var revoke = el('button', 'zsh-btn secondary small', 'Revoke');
        revoke.type = 'button';
        revoke.setAttribute('aria-label', 'Revoke share link ' + String(s.id));
        revoke.addEventListener('click', function () { revokeShare(s, revoke); });
        li.append(main, revoke);
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }).catch(function () {
      if (seq !== panelState.seq) return;
      box.textContent = '';
      box.appendChild(el('p', 'zsh-hint', 'Could not load active links.'));
    });
  }

  function revokeShare(share, btn) {
    if (!share || share.id === undefined) return;
    if (btn) btn.disabled = true;
    var url = panelState.mode === 'report'
      ? '/api/report/shares/' + encodeURIComponent(String(share.id))
      : '/api/share/' + encodeURIComponent(String(share.id));
    requestJson(url, { method: 'DELETE' }).then(function (res) {
      if (!res.ok) {
        if (btn) btn.disabled = false;
        setStatus(apiError(res, 'Could not revoke that link.'), true);
        return;
      }
      setStatus('Link revoked.', false);
      refreshShareList();
    }).catch(function () {
      if (btn) btn.disabled = false;
      setStatus('Could not revoke that link.', true);
    });
  }

  /* ── Report share panel ─────────────────────────────────────────────── */
  function currentReportDays() {
    try {
      if (window.ZivoProgress && typeof window.ZivoProgress.state === 'function') {
        var d = Number(window.ZivoProgress.state().days);
        if (d === 7 || d === 30 || d === 90) return d;
      }
    } catch (e) {}
    try {
      var active = document.querySelector('#reportCard [data-rpt-days].is-active');
      if (active) {
        var v = Number(active.getAttribute('data-rpt-days'));
        if (v === 7 || v === 30 || v === 90) return v;
      }
    } catch (e) {}
    return 30;
  }

  function buildReportForm(body) {
    var form = el('div', 'zsh-form');
    body.appendChild(form);
    form.appendChild(el('p', 'zsh-hint', 'Share a read-only progress summary with 7, 30 and 90 day windows. Choose what to include before creating the link.'));
    var row = el('div', 'zsh-row');
    var daysSel = buildSelect('zshReportDays', [[7, '7 days'], [30, '30 days'], [90, '90 days']], currentReportDays());
    var expSel = buildSelect('zshReportExpires', [[1, '1 day'], [7, '7 days'], [30, '30 days'], [90, '90 days']], 30);
    row.append(field('Report window', daysSel), field('Link expires in', expSel));
    var goalSel = buildSelect('zshReportGoal', [['', 'All goal spaces']], '');
    row.appendChild(field('Goal space (optional)', goalSel));
    form.appendChild(row);
    form.appendChild(checkbox('zshReportReflection', 'Include my latest weekly reflection', false));
    form.appendChild(checkbox('zshReportRedact', 'Hide my name (show "Learner")', true));
    var createBtn = el('button', 'zsh-btn', 'Create report link');
    createBtn.type = 'button';
    createBtn.id = 'zshReportCreate';
    form.appendChild(createBtn);
    form.appendChild(buildCreatedBox('report'));
    var status = el('p', 'zsh-status', '');
    status.id = 'zshPanelStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    form.appendChild(status);
    var listHead = el('h3', 'zsh-list-head', 'Active report links');
    body.appendChild(listHead);
    var listBox = el('div', '');
    listBox.id = 'zshShareList';
    body.appendChild(listBox);
    requestJson('/api/goal_spaces', { method: 'GET' }).then(function (res) {
      if (!res.ok || !res.data || !Array.isArray(res.data.goal_spaces)) return;
      var stillThere = document.getElementById('zshReportGoal');
      if (stillThere !== goalSel) return;
      res.data.goal_spaces.slice(0, 50).forEach(function (g) {
        if (!g || g.id === undefined || g.id === null) return;
        var opt = document.createElement('option');
        opt.value = String(g.id);
        opt.textContent = String(g.name || ('Goal space #' + String(g.id))).slice(0, 80);
        goalSel.appendChild(opt);
      });
    }).catch(function () {});
    createBtn.addEventListener('click', function () {
      if (panelState.creating) return;
      panelState.creating = true;
      createBtn.disabled = true;
      setStatus('Creating link...', false);
      var gidVal = String(goalSel.value || '').trim();
      var payload = {
        days: Number(daysSel.value) || 30,
        expires_days: Number(expSel.value) || 30,
        include_reflection: !!document.getElementById('zshReportReflection').checked,
        redact_name: !!document.getElementById('zshReportRedact').checked
      };
      if (gidVal) payload.goal_space_id = Number(gidVal);
      requestJson('/api/report/shares', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
      }).then(function (res) {
        panelState.creating = false;
        createBtn.disabled = false;
        if (!res.ok) { setStatus(apiError(res, 'Could not create the report link.'), true); return; }
        var share = res.data && res.data.share;
        if (!share || !share.url) { setStatus('Share link was not returned.', true); return; }
        showCreatedLink(share.url);
        setStatus('Report link created. Copy it now; it cannot be shown again.', false);
        refreshShareList();
      }).catch(function () {
        panelState.creating = false;
        createBtn.disabled = false;
        setStatus('Could not create the report link.', true);
      });
    });
    refreshShareList();
  }

  /* ── Artifact share panel (notes and diagrams) ──────────────────────── */
  function buildArtifactForm(body, kind, itemId) {
    var form = el('div', 'zsh-form');
    body.appendChild(form);
    var label = kind === 'diagram' ? 'diagram' : 'note';
    form.appendChild(el('p', 'zsh-hint', 'Create a read-only public page for this saved ' + label + '. Anyone with the link can view it until it expires or you revoke it.'));
    var row = el('div', 'zsh-row');
    var expSel = buildSelect('zshArtifactExpires', [[1, '1 day'], [7, '7 days'], [30, '30 days'], [90, '90 days'], [180, '180 days'], [365, '365 days']], 30);
    row.appendChild(field('Link expires in', expSel));
    form.appendChild(row);
    var createBtn = el('button', 'zsh-btn', 'Create ' + label + ' link');
    createBtn.type = 'button';
    createBtn.id = 'zshArtifactCreate';
    form.appendChild(createBtn);
    form.appendChild(buildCreatedBox(label));
    var status = el('p', 'zsh-status', '');
    status.id = 'zshPanelStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    form.appendChild(status);
    var listHead = el('h3', 'zsh-list-head', 'Active ' + label + ' links');
    body.appendChild(listHead);
    var listBox = el('div', '');
    listBox.id = 'zshShareList';
    body.appendChild(listBox);
    createBtn.addEventListener('click', function () {
      if (panelState.creating) return;
      panelState.creating = true;
      createBtn.disabled = true;
      setStatus('Creating link...', false);
      requestJson('/api/share', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: kind, item_id: Number(itemId), expires_days: Number(expSel.value) || 30 })
      }).then(function (res) {
        panelState.creating = false;
        createBtn.disabled = false;
        if (!res.ok) { setStatus(apiError(res, 'Could not create the share link.'), true); return; }
        var share = res.data && res.data.share;
        if (!share || !share.url) { setStatus('Share link was not returned.', true); return; }
        showCreatedLink(share.url);
        setStatus('Link created. Copy it now; it cannot be shown again.', false);
        refreshShareList();
      }).catch(function () {
        panelState.creating = false;
        createBtn.disabled = false;
        setStatus('Could not create the share link.', true);
      });
    });
    refreshShareList();
  }

  function openReportPanel() {
    openPanel('report', {});
  }

  function openArtifactPanel(kind, itemId, title) {
    if (kind !== 'note' && kind !== 'diagram') return;
    if (!itemId) return;
    openPanel('artifact', { kind: kind, itemId: String(itemId), title: title || '' });
  }

  function openPanel(mode, opts) {
    injectStyles();
    ensureOverlay();
    panelState.lastFocus = document.activeElement;
    panelState.mode = mode;
    panelState.kind = opts.kind || '';
    panelState.itemId = opts.itemId || null;
    panelState.title = opts.title || '';
    panelState.creating = false;
    panelState.seq += 1;
    var overlay = document.getElementById('zshOverlay');
    var panel = document.getElementById('zshPanel');
    var title = document.getElementById('zshPanelTitle');
    var sub = document.getElementById('zshPanelSub');
    var body = document.getElementById('zshPanelBody');
    if (!overlay || !panel || !title || !body) return;
    body.textContent = '';
    panelState.open = true;
    overlay.hidden = false;
    if (mode === 'report') {
      title.textContent = 'Share progress report';
      if (sub) sub.textContent = 'Create a read-only report link. Links can be revoked at any time.';
      buildReportForm(body);
    } else {
      var isDiagram = panelState.kind === 'diagram';
      title.textContent = isDiagram ? 'Share diagram' : 'Share note';
      if (sub) sub.textContent = (panelState.title ? String(panelState.title).slice(0, 120) : (isDiagram ? 'Saved diagram' : 'Saved note')) + ' - read-only link, revocable at any time.';
      buildArtifactForm(body, panelState.kind, panelState.itemId);
    }
    overlay.hidden = false;
    panelState.open = true;
    try { panel.focus({ preventScroll: true }); } catch (e) {}
  }

  /* ── DOM injection: report card, notes, diagrams ────────────────────── */
  function makeShareButton(label, onClick, cls) {
    var b = el('button', cls || 'pg-btn is-sm zsh-share-btn', label || 'Share');
    b.type = 'button';
    b.setAttribute('aria-label', label || 'Share');
    b.addEventListener('click', function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      onClick(ev);
    });
    return b;
  }

  function enhanceReportCard() {
    if (!document.body || document.body.dataset.page !== 'progress') return;
    var card = document.getElementById('reportCard');
    if (!card) return;
    if (card.querySelector('.zsh-report-share-btn')) return;
    var btn = makeShareButton('Share report', function () { openReportPanel(); }, 'pg-btn is-sm zsh-share-btn zsh-report-share-btn');
    btn.id = 'rptShareBtn';
    var controls = card.querySelector('.rpt-controls');
    if (controls) controls.appendChild(btn);
    else card.appendChild(btn);
  }

  function noteState() {
    try { return (window.ZivoNotes && typeof window.ZivoNotes.state === 'function') ? window.ZivoNotes.state() : null; }
    catch (e) { return null; }
  }

  function diagramState() {
    try { return (window.ZivoDiagrams && typeof window.ZivoDiagrams.state === 'function') ? window.ZivoDiagrams.state() : null; }
    catch (e) { return null; }
  }

  function cardText(card, selector) {
    try {
      var n = card.querySelector(selector);
      return n && n.textContent ? String(n.textContent).trim() : '';
    } catch (e) { return ''; }
  }

  var artifactFetchState = { note: 0, diagram: 0 };

  function fillArtifactIds(kind) {
    var now = Date.now();
    if (artifactFetchState[kind] && now - artifactFetchState[kind] < 5000) return;
    var selector = kind === 'note' ? '#pageNotes .ns-note-card' : '#pageDiagrams .dg-card';
    var idKey = kind === 'note' ? 'noteId' : 'diagramId';
    var cards = document.querySelectorAll(selector);
    var missing = [];
    for (var i = 0; i < cards.length; i++) {
      if (!cards[i].dataset || !cards[i].dataset[idKey]) missing.push(cards[i]);
    }
    if (!missing.length) return;
    artifactFetchState[kind] = now;
    var url = kind === 'note' ? '/api/notes?limit=100' : '/api/diagrams?limit=100';
    requestJson(url, { method: 'GET' }).then(function (res) {
      if (!res.ok || !res.data) return;
      var list = kind === 'note' ? res.data.notes : res.data.diagrams;
      if (!Array.isArray(list)) return;
      var titleKey = kind === 'note' ? 'title' : 'title';
      var byTitle = {};
      list.forEach(function (it) {
        if (!it || it.id === undefined || it.id === null) return;
        var t = '';
        if (kind === 'note' && it.content && typeof it.content === 'object' && it.content.title) t = String(it.content.title);
        else if (it[titleKey]) t = String(it[titleKey]);
        t = t.trim().toLowerCase();
        if (t) byTitle[t] = String(it.id);
      });
      var cardsNow = document.querySelectorAll(selector);
      var changed = false;
      for (var j = 0; j < cardsNow.length; j++) {
        var card = cardsNow[j];
        if (card.dataset && card.dataset[idKey]) continue;
        var title = cardText(card, kind === 'note' ? '.ns-note-title' : '.dg-card-title').toLowerCase();
        if (title && byTitle[title]) {
          card.dataset[idKey] = byTitle[title];
          changed = true;
        }
      }
      if (changed) scheduleScan();
    }).catch(function () {});
  }

  function enhanceNotes() {
    if (!document.body || document.body.dataset.page !== 'notes') return;
    var st = noteState();
    var currentId = st && st.current && st.current.id ? String(st.current.id) : '';
    var toolbar = document.querySelector('#pageNotes .ns-toolbar') || document.querySelector('.ns-toolbar');
    if (toolbar) {
      var tbBtn = toolbar.querySelector('.zsh-notes-toolbar-btn');
      if (!tbBtn && !toolbar.querySelector('.zsh-share-btn')) {
        tbBtn = makeShareButton('Share', function () {
          var s = noteState();
          var id = s && s.current && s.current.id ? String(s.current.id) : '';
          var title = s && s.current && s.current.title ? String(s.current.title) : '';
          if (id) openArtifactPanel('note', id, title);
        }, 'pg-btn is-sm zsh-share-btn zsh-notes-toolbar-btn');
        toolbar.insertBefore(tbBtn, toolbar.querySelector('.ns-toolbar-spacer') || null);
      }
      if (tbBtn) {
        tbBtn.hidden = !currentId;
        tbBtn.disabled = !currentId || !!(st && (st.saving || st.busy));
      }
    }
    var noteCards = document.querySelectorAll('#pageNotes .ns-note-card');
    var notesMissingId = false;
    for (var nci = 0; nci < noteCards.length; nci++) {
      if (!noteCards[nci].dataset || !noteCards[nci].dataset.noteId) { notesMissingId = true; break; }
    }
    if (notesMissingId) fillArtifactIds('note');
    var cards = document.querySelectorAll('#pageNotes .ns-note-card');
    for (var i = 0; i < cards.length; i++) {
      (function (card) {
        var id = card.dataset ? String(card.dataset.noteId || '') : '';
        var actions = card.querySelector('.ns-note-actions');
        if (!actions) return;
        var existing = actions.querySelector('.zsh-card-share-btn');
        if (!id) { if (existing) existing.hidden = true; return; }
        if (!existing) {
          existing = makeShareButton('Share', function (ev) {
            var c = ev.currentTarget && ev.currentTarget.closest ? ev.currentTarget.closest('.ns-note-card') : card;
            var cid = c && c.dataset ? String(c.dataset.noteId || '') : '';
            if (cid) openArtifactPanel('note', cid, cardText(c, '.ns-note-title'));
          }, 'pg-btn is-sm zsh-share-btn zsh-card-share-btn');
          existing.setAttribute('aria-label', 'Share note sheet');
          var del = actions.querySelector('[data-ns-delete-note]');
          if (del) actions.insertBefore(existing, del);
          else actions.appendChild(existing);
        }
        existing.hidden = false;
      })(cards[i]);
    }
  }

  function enhanceDiagrams() {
    if (!document.body || document.body.dataset.page !== 'diagrams') return;
    var st = diagramState();
    var currentId = st && st.current && st.current.id ? String(st.current.id) : '';
    var toolbar = document.querySelector('#pageDiagrams .dg-toolbar') || document.querySelector('.dg-toolbar');
    if (toolbar) {
      var tbBtn = toolbar.querySelector('.zsh-diagrams-toolbar-btn');
      if (!tbBtn && !toolbar.querySelector('.zsh-share-btn')) {
        tbBtn = makeShareButton('Share', function () {
          var s = diagramState();
          var id = s && s.current && s.current.id ? String(s.current.id) : '';
          var title = s && s.current && s.current.title ? String(s.current.title) : '';
          if (id) openArtifactPanel('diagram', id, title);
        }, 'pg-btn is-sm zsh-share-btn zsh-diagrams-toolbar-btn');
        toolbar.insertBefore(tbBtn, toolbar.querySelector('.dg-toolbar-spacer') || null);
      }
      if (tbBtn) {
        tbBtn.hidden = !currentId;
        tbBtn.disabled = !currentId || !!(st && (st.busy || st.loading));
      }
    }
    var diagCards = document.querySelectorAll('#pageDiagrams .dg-card');
    var diagMissingId = false;
    for (var dci = 0; dci < diagCards.length; dci++) {
      if (!diagCards[dci].dataset || !diagCards[dci].dataset.diagramId) { diagMissingId = true; break; }
    }
    if (diagMissingId) fillArtifactIds('diagram');
    var cards = document.querySelectorAll('#pageDiagrams .dg-card');
    for (var i = 0; i < cards.length; i++) {
      (function (card) {
        var id = card.dataset ? String(card.dataset.diagramId || '') : '';
        var actions = card.querySelector('.dg-card-actions');
        if (!actions) return;
        var existing = actions.querySelector('.zsh-card-share-btn');
        if (!id) { if (existing) existing.hidden = true; return; }
        if (!existing) {
          existing = makeShareButton('Share', function (ev) {
            var c = ev.currentTarget && ev.currentTarget.closest ? ev.currentTarget.closest('.dg-card') : card;
            var cid = c && c.dataset ? String(c.dataset.diagramId || '') : '';
            if (cid) openArtifactPanel('diagram', cid, cardText(c, '.dg-card-title'));
          }, 'pg-btn is-sm zsh-share-btn zsh-card-share-btn');
          existing.setAttribute('aria-label', 'Share diagram');
          var del = actions.querySelector('[data-dg-delete-diagram]');
          if (del) actions.insertBefore(existing, del);
          else actions.appendChild(existing);
        }
        existing.hidden = false;
      })(cards[i]);
    }
  }

  /* ── Practice hub: quiz pack import / export ────────────────────────── */
  function reloadPracticePacks() {
    try {
      if (window.ZivoPractice && typeof window.ZivoPractice.reload === 'function') {
        window.ZivoPractice.reload();
        return;
      }
    } catch (e) {}
    try { if (typeof window.prLoadTab === 'function') window.prLoadTab('packs'); } catch (e) {}
  }

  function downloadPack(packId) {
    var url = '/api/quiz_packs/' + encodeURIComponent(String(packId)) + '/export';
    fetch(url, { method: 'GET', credentials: 'same-origin', cache: 'no-store' }).then(function (r) {
      return r.text().then(function (text) {
        if (!r.ok) {
          var msg = 'Could not export that quiz pack.';
          try { var obj = JSON.parse(text || '{}'); if (obj && obj.error) msg = String(obj.error); } catch (e) {}
          throw new Error(msg);
        }
        return text;
      });
    }).then(function (text) {
      var blob = new Blob([text], { type: 'application/json' });
      var blobUrl = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = blobUrl;
      a.download = 'zivo-quizpack-' + String(packId) + '.json';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        try { document.body.removeChild(a); } catch (e) {}
        try { URL.revokeObjectURL(blobUrl); } catch (e) {}
      }, 400);
      toastMsg('Quiz pack exported');
    }).catch(function (e) {
      toastMsg((e && e.message) ? String(e.message) : 'Could not export that quiz pack.');
    });
  }

  function buildPackToolsCard() {
    var card = el('section', 'pg-card zsh-pack-tools');
    card.id = 'zshPackToolsCard';
    card.appendChild(el('h2', 'pg-card-title', 'Export and import quiz packs'));
    card.appendChild(el('p', 'pg-card-sub', 'Move quiz packs as JSON files. Imported packs are validated, capped at 12 questions and deduplicated against your question bank. Use Export JSON on a saved pack to download it.'));
    var form = el('div', 'zsh-form');
    card.appendChild(form);
    var lblFile = el('label', 'zsh-field-label', 'Choose a pack JSON file (max 64 KB)');
    lblFile.setAttribute('for', 'zshPackFile');
    var fileInput = document.createElement('input');
    fileInput.type = 'file';
    fileInput.id = 'zshPackFile';
    fileInput.className = 'zsh-file';
    fileInput.accept = '.json,application/json';
    var ta = document.createElement('textarea');
    ta.id = 'zshPackPaste';
    ta.className = 'pr-textarea zsh-pack-textarea';
    ta.placeholder = 'Or paste quiz pack JSON here';
    ta.setAttribute('aria-label', 'Quiz pack JSON');
    var btn = el('button', 'pg-btn is-sm is-primary', 'Import pack');
    btn.type = 'button';
    btn.id = 'zshPackImportBtn';
    var status = el('p', 'pr-note zsh-pack-status' + (lastPackImport.err ? ' is-error' : ''), lastPackImport.msg || '');
    status.id = 'zshPackImportStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    function setPackStatus(msg, isErr) {
      lastPackImport = { msg: msg || '', err: !!isErr };
      status.textContent = msg || '';
      status.className = 'pr-note zsh-pack-status' + (isErr ? ' is-error' : '');
    }
    fileInput.addEventListener('change', function () {
      var f = fileInput.files && fileInput.files[0];
      if (!f) return;
      if (Number(f.size) > 65536) {
        setPackStatus('That file is larger than 64 KB.', true);
        fileInput.value = '';
        return;
      }
      try {
        var reader = new FileReader();
        reader.onload = function () {
          ta.value = String(reader.result || '');
          setPackStatus('File loaded. Press Import pack to add it.', false);
        };
        reader.onerror = function () { setPackStatus('Could not read that file.', true); };
        reader.readAsText(f);
      } catch (e) {
        setPackStatus('Could not read that file.', true);
      }
    });
    btn.addEventListener('click', function () {
      var text = String(ta.value || '').trim();
      if (!text) { setPackStatus('Paste quiz pack JSON or choose a file first.', true); return; }
      var obj;
      try { obj = JSON.parse(text); } catch (e) { setPackStatus('That is not valid JSON. Check the file and try again.', true); return; }
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) { setPackStatus('A quiz pack must be a JSON object.', true); return; }
      btn.disabled = true;
      setPackStatus('Importing quiz pack...', false);
      requestJson('/api/quiz_packs/import', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(obj)
      }).then(function (res) {
        btn.disabled = false;
        if (!res.ok) { setPackStatus(apiError(res, 'Could not import that quiz pack.'), true); return; }
        var d = res.data || {};
        var msg = 'Imported ' + plural(d.added, 'new question') + '; ' + plural(d.duplicates, 'question') + ' already in your bank. Pack total: ' + (Number(d.total_items) || 0) + '.';
        setPackStatus(msg, false);
        ta.value = '';
        fileInput.value = '';
        toastMsg('Quiz pack imported');
        reloadPracticePacks();
      }).catch(function () {
        btn.disabled = false;
        setPackStatus('Could not import that quiz pack.', true);
      });
    });
    form.append(lblFile, fileInput, ta, btn, status);
    return card;
  }

  function enhancePractice() {
    if (!document.body || document.body.dataset.page !== 'practice') return;
    var body = document.getElementById('prBody');
    if (!body) return;
    var tab = '';
    try { if (window.ZivoPractice && typeof window.ZivoPractice.state === 'function') tab = String(window.ZivoPractice.state().tab || ''); } catch (e) {}
    if (tab !== 'packs' && !body.querySelector('#prPackGenerate')) return;
    if (!document.getElementById('zshPackToolsCard')) {
      var layout = body.querySelector('.pr-layout');
      var stacks = layout ? layout.querySelectorAll('.pr-stack') : [];
      var host = stacks.length ? stacks[stacks.length - 1] : layout;
      if (host) host.appendChild(buildPackToolsCard());
    }
    var rows = body.querySelectorAll('.pr-row');
    for (var i = 0; i < rows.length; i++) {
      (function (row) {
        var titleEl = row.querySelector('.pr-row-title');
        if (!titleEl) return;
        var m = /Quiz pack #(\d{1,12})/.exec(String(titleEl.textContent || ''));
        if (!m) return;
        var packId = m[1];
        var side = row.querySelector('.pr-row-side');
        if (!side) return;
        if (side.querySelector('[data-zsh-export-pack]')) return;
        var expBtn = makeShareButton('Export JSON', function () { downloadPack(packId); }, 'pg-btn is-sm zsh-share-btn');
        expBtn.setAttribute('data-zsh-export-pack', packId);
        expBtn.setAttribute('aria-label', 'Export quiz pack ' + packId + ' as JSON');
        side.appendChild(expBtn);
      })(rows[i]);
    }
  }

  /* ── Observer and boot ──────────────────────────────────────────────── */
  function scan() {
    try { enhanceReportCard(); } catch (e) {}
    try { enhanceNotes(); } catch (e) {}
    try { enhanceDiagrams(); } catch (e) {}
    try { enhancePractice(); } catch (e) {}
  }

  function scheduleScan() {
    if (scanTimer) return;
    scanTimer = setTimeout(function () { scanTimer = 0; scan(); }, 60);
  }

  function boot() {
    injectStyles();
    if (typeof MutationObserver !== 'undefined') {
      try {
        var target = document.body || document.documentElement;
        if (target) {
          new MutationObserver(scheduleScan).observe(target, { childList: true, subtree: true });
        }
      } catch (e) {}
    }
    scan();
    setTimeout(scan, 250);
  }

  window.ZivoShare = {
    openReport: openReportPanel,
    openArtifact: openArtifactPanel,
    close: closePanel,
    copyText: copyText,
    downloadPack: downloadPack,
    refresh: scheduleScan,
    state: function () {
      return {
        open: panelState.open, mode: panelState.mode, kind: panelState.kind,
        itemId: panelState.itemId, lastPackImport: { msg: lastPackImport.msg, err: lastPackImport.err }
      };
    }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
