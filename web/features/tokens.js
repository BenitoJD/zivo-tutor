/* Zivo Workstream G frontend: API tokens + MCP config, Automations console,
   Capture to Zivo bookmarklet and client capture fallback, Plan busy times. */
(function () {
  'use strict';
  if (window.__zivoIntegrationsUiLoaded) return;
  window.__zivoIntegrationsUiLoaded = true;

  var ALL_SCOPES = ['read', 'chat', 'review', 'write', 'automation'];
  var CORE_HOOK_EVENTS = ['turn_finished', 'review_due', 'backup_done', 'diagram_finished'];
  var MAX_BUSY_BYTES = 400 * 1024;
  var BOOKMARKLET = "javascript:(function(){window.open(location.origin+'/?capture='+encodeURIComponent(location.href)+'&title='+encodeURIComponent(document.title),'_blank')})()";

  var state = {
    tokensLoaded: false, tokensLoading: false, tokensError: '', tokens: [],
    creating: false, createError: '', reveal: null,
    formName: '', formScopes: ALL_SCOPES.slice(), formExpiry: 90,
    revokeBusy: {},
    hooksLoaded: false, hooksLoading: false, hooksError: '', hooks: [], hookEvents: [],
    hookFormUrl: '', hookFormSecret: '', hookFormEvents: null, addingHook: false, addHookError: '',
    hookStatus: {}, hookBusy: {},
    deliveries: {}, deliveriesLoading: {}, deliveriesError: {}, deliveriesOpen: {},
    deliveryRetryBusy: {},
    busyLoaded: false, busyLoading: false, busyError: '', busyBlocks: [], busyCount: 0,
    busyPaste: '', busyFile: null, busyImporting: false, busyClearing: false,
    busyStatus: '', busyStatusError: false,
    nextDeadline: undefined, nextDeadlineLoading: false
  };

  /* ── helpers ─────────────────────────────────────────────────────────── */
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function btn(label, cls, onClick) {
    var b = el('button', cls || 'pg-btn is-sm', label);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }
  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }
  function ztkErr(res, fallback) {
    try {
      if (res && res.data && res.data.error) return String(res.data.error).slice(0, 240);
    } catch (e) {}
    return String(fallback || 'Something went wrong.').slice(0, 240);
  }
  function ztkApi(url, opts) {
    opts = opts || {};
    if (!opts.credentials) opts.credentials = 'same-origin';
    try {
      if (typeof apiJson === 'function') return Promise.resolve(apiJson(url, opts));
    } catch (e) {}
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        return { ok: !!r.ok && !(d && d.ok === false), status: r.status, data: d || {} };
      });
    }).catch(function (e) {
      return { ok: false, status: 0, data: { ok: false, error: (e && e.message) ? String(e.message) : 'Could not reach Zivo.' } };
    });
  }
  function fmtWhen(value) {
    if (!value) return 'Never';
    try {
      var d = new Date(value);
      if (isNaN(d.getTime())) return String(value);
      return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch (e) { return String(value); }
  }
  function fmtBlockTime(block) {
    if (!block) return '';
    if (block.all_day) {
      var s = block.starts_at ? String(block.starts_at).slice(0, 10) : '';
      return s + ' (all day)';
    }
    return fmtWhen(block.starts_at) + ' - ' + fmtWhen(block.ends_at);
  }
  function copyText(text, statusEl, okMsg) {
    function done(ok) {
      if (statusEl) statusEl.textContent = ok ? okMsg : 'Copy failed. Select the text and copy it manually.';
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(String(text)).then(function () { done(true); }, function () { fallbackCopy(text, done); });
        return;
      }
    } catch (e) {}
    fallbackCopy(text, done);
  }
  function fallbackCopy(text, done) {
    try {
      var ta = document.createElement('textarea');
      ta.value = String(text);
      ta.setAttribute('readonly', 'readonly');
      ta.className = 'ztk-offscreen';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      done(!!ok);
    } catch (e) { done(false); }
  }
  function makeLive(id) {
    var live = el('div', 'ztk-live');
    if (id) live.id = id;
    live.setAttribute('aria-live', 'polite');
    return live;
  }
  function setLive(node, message, isError) {
    if (!node) return;
    node.textContent = message ? String(message) : '';
    node.className = 'ztk-live' + (isError ? ' is-error' : (message ? ' is-ok' : ''));
  }

  /* ── CSS ─────────────────────────────────────────────────────────────── */
  function injectCss() {
    if (document.getElementById('ztk-style')) return;
    var style = document.createElement('style');
    style.id = 'ztk-style';
    style.textContent = [
      '.ztk-section{border:1px solid var(--line,#deded9);border-radius:10px;padding:12px;margin:12px 0;background:var(--surface,#fff)}',
      '.ztk-form-grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));align-items:end}',
      '.ztk-field{display:flex;flex-direction:column;gap:4px;font-size:13px;min-width:0}',
      '.ztk-field>span{font-weight:600;color:var(--ink,#111)}',
      '.ztk-field input[type="text"],.ztk-field input[type="url"],.ztk-field input[type="password"],.ztk-field select,.ztk-field textarea,.ztk-textarea{border:1px solid var(--line-strong,#c9c9c3);border-radius:8px;padding:8px 10px;background:var(--surface,#fff);color:var(--ink,#111);font:inherit;font-size:14px;min-width:0;max-width:100%}',
      '.ztk-field textarea,.ztk-textarea{width:100%;box-sizing:border-box;min-height:84px;resize:vertical}',
      '.ztk-checks{display:flex;flex-wrap:wrap;gap:8px 14px;margin:6px 0}',
      '.ztk-check{display:inline-flex;align-items:center;gap:5px;font-size:13px;color:var(--ink,#111)}',
      '.ztk-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}',
      '.ztk-row{border:1px solid var(--line,#deded9);border-radius:8px;padding:10px;margin-top:8px;background:var(--surface,#fff);min-width:0}',
      '.ztk-row-head{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;justify-content:space-between}',
      '.ztk-row-title{font-weight:600;color:var(--ink,#111);word-break:break-word;min-width:0}',
      '.ztk-meta{font-size:12.5px;color:var(--muted,#5c5c58);margin-top:4px;word-break:break-word}',
      '.ztk-chip{display:inline-block;border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;padding:1px 8px;font-size:12px;color:var(--ink,#111);background:var(--surface,#fff);margin:0 4px 4px 0}',
      '.ztk-chip.is-good{border-color:#2f6f44;color:#245c37}',
      '.ztk-chip.is-bad{border-color:#b44738;color:#8f3529}',
      '.ztk-chip.is-muted{color:var(--muted,#5c5c58)}',
      '.ztk-code{display:block;border:1px solid var(--line,#deded9);border-radius:8px;padding:10px;background:var(--surface-3,#f4f4f1);color:var(--ink,#111);font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;word-break:break-all;margin:8px 0;max-width:100%;box-sizing:border-box}',
      '.ztk-reveal{border:1px solid #b8860b;border-radius:10px;padding:12px;margin:10px 0;background:var(--surface,#fff)}',
      '.ztk-reveal h3{margin:0 0 4px;font-size:15px;color:var(--ink,#111)}',
      '.ztk-warn{font-size:13px;color:#8a5a00;margin:4px 0 8px}',
      '.ztk-live{font-size:13px;min-height:18px;margin-top:6px;color:var(--muted,#5c5c58);word-break:break-word}',
      '.ztk-live.is-error{color:#b44738}.ztk-live.is-ok{color:#245c37}',
      '.ztk-hint{font-size:12.5px;color:var(--muted,#5c5c58);margin:6px 0}',
      '.ztk-token-row{border-top:1px solid var(--line,#deded9);padding:10px 0}',
      '.ztk-token-row:first-child{border-top:0}',
      '.ztk-delivery-row{border:1px solid var(--line,#deded9);border-radius:8px;padding:8px;margin-top:6px;background:var(--surface,#fff);font-size:13px}',
      '.ztk-delivery-head{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;justify-content:space-between}',
      '.ztk-details{margin-top:8px;border-top:1px solid var(--line,#deded9);padding-top:8px}',
      '.ztk-details>summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--ink,#111)}',
      '.ztk-bookmarklet-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}',
      '.ztk-bookmarklet-link{display:inline-block;border:1px solid var(--line-strong,#c9c9c3);border-radius:8px;padding:7px 12px;background:var(--surface-3,#f4f4f1);color:var(--ink,#111);text-decoration:none;font-weight:600;cursor:grab}',
      '.ztk-capture-banner{position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:70;display:flex;gap:10px;align-items:center;max-width:92vw;border:1px solid var(--line-strong,#c9c9c3);border-radius:10px;padding:8px 12px;background:var(--surface,#fff);color:var(--ink,#111);font-size:13.5px}',
      '.ztk-capture-banner.is-error{border-color:#b44738;color:#8f3529}',
      '.ztk-capture-banner button{border:1px solid var(--line-strong,#c9c9c3);border-radius:6px;padding:3px 8px;background:var(--surface,#fff);color:var(--ink,#111);font:inherit;cursor:pointer}',
      '.ztk-offscreen{position:fixed;left:-9999px;top:0;opacity:0}',
      '@media(max-width:480px){.ztk-form-grid{grid-template-columns:1fr}.ztk-actions{gap:6px}.ztk-capture-banner{left:8px;right:8px;transform:none;max-width:none}}'
    ].join('\n');
    (document.head || document.documentElement).appendChild(style);
  }

  /* ── API tokens and MCP (Account) ────────────────────────────────────── */
  function loadTokens(force) {
    if (state.tokensLoading) return;
    if (state.tokensLoaded && !force) { renderTokensCard(); return; }
    state.tokensLoading = true;
    state.tokensError = '';
    renderTokensCard();
    ztkApi('/api/tokens', { method: 'GET', cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not load API tokens.'));
      state.tokens = Array.isArray(res.data.tokens) ? res.data.tokens : [];
      state.tokensLoaded = true;
    }).catch(function (e) {
      state.tokensError = (e && e.message) ? String(e.message) : 'Could not load API tokens.';
    }).then(function () {
      state.tokensLoading = false;
      renderTokensCard();
    });
  }

  function clearReveal() {
    state.reveal = null;
    var node = document.getElementById('ztkTokenReveal');
    if (node && node.parentNode) node.parentNode.removeChild(node);
  }

  function createToken() {
    if (state.creating) return;
    var name = String(state.formName || '').trim();
    var scopes = ALL_SCOPES.filter(function (s) { return state.formScopes.indexOf(s) >= 0; });
    if (!name) { state.createError = 'Give the token a name first.'; renderTokensCard(); return; }
    if (!scopes.length) { state.createError = 'Select at least one scope.'; renderTokensCard(); return; }
    state.creating = true;
    state.createError = '';
    renderTokensCard();
    var expiry = parseInt(state.formExpiry, 10) || 90;
    ztkApi('/api/tokens', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, scopes: scopes, expires_days: expiry })
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not create that token.'));
      var token = res.data && res.data.token ? String(res.data.token) : '';
      if (!token) throw new Error('The server did not return a token.');
      state.reveal = { token: token, meta: res.data.token_meta || {} };
      state.formName = '';
      state.formExpiry = 90;
      state.formScopes = ALL_SCOPES.slice();
      state.tokensLoaded = false;
      state.creating = false;
      loadTokens(true);
    }).catch(function (e) {
      state.creating = false;
      state.createError = (e && e.message) ? String(e.message) : 'Could not create that token.';
      renderTokensCard();
    });
  }

  function revokeToken(tok) {
    if (!tok || !tok.id || state.revokeBusy[tok.id]) return;
    var label = tok.name || tok.prefix || ('token ' + tok.id);
    if (!window.confirm('Revoke token "' + label + '"? Any client using it will stop working.')) return;
    state.revokeBusy[tok.id] = true;
    state.tokensError = '';
    renderTokensCard();
    ztkApi('/api/tokens/' + encodeURIComponent(String(tok.id)), { method: 'DELETE' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not revoke that token.'));
      state.tokensLoaded = false;
      state.revokeBusy[tok.id] = false;
      loadTokens(true);
    }).catch(function (e) {
      state.revokeBusy[tok.id] = false;
      state.tokensError = (e && e.message) ? String(e.message) : 'Could not revoke that token.';
      renderTokensCard();
    });
  }

  function buildRevealPanel(reveal) {
    var wrap = el('div', 'ztk-reveal');
    wrap.id = 'ztkTokenReveal';
    wrap.appendChild(el('h3', '', 'Copy your new token now'));
    wrap.appendChild(el('p', 'ztk-warn', 'This raw token is shown once. It cannot be retrieved later. Store it in your MCP client or password manager.'));
    var tokenPre = el('pre', 'ztk-code', reveal.token);
    wrap.appendChild(tokenPre);
    var origin = 'https://your-zivo-host';
    try { if (location && location.origin && location.origin !== 'null') origin = location.origin; } catch (e) {}
    var configText = 'ZIVO_MCP_URL=' + origin + '\nZIVO_TOKEN=' + reveal.token;
    wrap.appendChild(el('div', 'ztk-hint', 'MCP client environment'));
    var cfgPre = el('pre', 'ztk-code', configText);
    wrap.appendChild(cfgPre);
    var status = el('div', 'ztk-live');
    status.id = 'ztkRevealStatus';
    status.setAttribute('aria-live', 'polite');
    var actions = el('div', 'ztk-actions');
    actions.appendChild(btn('Copy token', 'pg-btn is-sm is-primary', function () { copyText(reveal.token, status, 'Token copied.'); }));
    actions.appendChild(btn('Copy MCP config', 'pg-btn is-sm', function () { copyText(configText, status, 'Config copied.'); }));
    actions.appendChild(btn('Dismiss', 'pg-btn is-sm', function () {
      clearReveal();
      renderTokensCard();
    }));
    wrap.appendChild(actions);
    wrap.appendChild(status);
    return wrap;
  }

  function tokenStatus(tok) {
    if (tok.revoked_at) return { label: 'Revoked', cls: 'ztk-chip is-muted' };
    if (tok.expires_at) {
      var exp = new Date(tok.expires_at);
      if (!isNaN(exp.getTime()) && exp.getTime() <= Date.now()) return { label: 'Expired', cls: 'ztk-chip is-muted' };
    }
    return { label: 'Active', cls: 'ztk-chip is-good' };
  }

  function renderTokensCard() {
    var card = document.getElementById('ztk-tokens-card');
    if (!card) return;
    clear(card);
    card.appendChild(el('h2', 'pg-card-title', 'API tokens and MCP'));
    card.appendChild(el('p', 'pg-card-sub', 'Scoped tokens let MCP clients and scripts work with this workspace. Tokens are stored as hashes, shown once, and expire automatically.'));

    var live = makeLive('ztkTokensLive');
    live.className = 'ztk-live' + ((state.createError || state.tokensError) ? ' is-error' : '');
    live.textContent = state.createError || state.tokensError || '';
    card.appendChild(live);

    if (state.reveal) card.appendChild(buildRevealPanel(state.reveal));

    var formWrap = el('div', 'ztk-section');
    formWrap.appendChild(el('div', 'ztk-row-title', 'Create a token'));
    var grid = el('div', 'ztk-form-grid');
    var nameField = el('label', 'ztk-field');
    nameField.appendChild(el('span', '', 'Token name'));
    var nameInput = document.createElement('input');
    nameInput.type = 'text';
    nameInput.id = 'ztkTokenName';
    nameInput.maxLength = 80;
    nameInput.placeholder = 'e.g. Claude Desktop';
    nameInput.value = state.formName;
    nameInput.addEventListener('input', function () { state.formName = nameInput.value; });
    nameField.appendChild(nameInput);
    grid.appendChild(nameField);
    var expField = el('label', 'ztk-field');
    expField.appendChild(el('span', '', 'Expiry'));
    var expSel = document.createElement('select');
    expSel.id = 'ztkTokenExpiry';
    [30, 90, 180, 365].forEach(function (days) {
      var opt = document.createElement('option');
      opt.value = String(days);
      opt.textContent = days + ' days';
      if (Number(state.formExpiry) === days) opt.selected = true;
      expSel.appendChild(opt);
    });
    expSel.addEventListener('change', function () { state.formExpiry = parseInt(expSel.value, 10) || 90; });
    expField.appendChild(expSel);
    grid.appendChild(expField);
    formWrap.appendChild(grid);
    var scopesField = el('div', 'ztk-field');
    scopesField.appendChild(el('span', '', 'Scopes'));
    formWrap.appendChild(scopesField);
    var checks = el('div', 'ztk-checks');
    ALL_SCOPES.forEach(function (scope) {
      var lab = el('label', 'ztk-check');
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.value = scope;
      cb.checked = state.formScopes.indexOf(scope) >= 0;
      cb.addEventListener('change', function () {
        if (cb.checked) {
          if (state.formScopes.indexOf(scope) < 0) state.formScopes.push(scope);
        } else {
          state.formScopes = state.formScopes.filter(function (s) { return s !== scope; });
        }
      });
      lab.appendChild(cb);
      lab.appendChild(el('span', '', scope));
      checks.appendChild(lab);
    });
    formWrap.appendChild(checks);
    formWrap.appendChild(el('p', 'ztk-hint', 'read: sessions, library, plan and profile. chat: tutor turns. review: review, quiz, exam and code review answers. write: create and edit study content. automation: webhooks, feeds and busy calendar.'));
    var createRow = el('div', 'ztk-actions');
    var createBtn = btn(state.creating ? 'Creating...' : 'Create token', 'pg-btn is-sm is-primary', createToken);
    createBtn.id = 'ztkTokenCreateBtn';
    createBtn.disabled = !!state.creating;
    createRow.appendChild(createBtn);
    formWrap.appendChild(createRow);
    card.appendChild(formWrap);

    card.appendChild(el('div', 'ztk-row-title', 'Workspace tokens'));
    if (state.tokensLoading && !state.tokensLoaded) {
      card.appendChild(el('p', 'ztk-hint', 'Loading tokens...'));
    } else if (!state.tokens.length) {
      card.appendChild(el('p', 'ztk-hint', state.tokensLoaded ? 'No API tokens yet.' : 'Token list unavailable.'));
    } else {
      var list = el('div', 'ztk-section');
      state.tokens.forEach(function (tok) {
        var row = el('div', 'ztk-token-row');
        var head = el('div', 'ztk-row-head');
        var title = el('div', 'ztk-row-title');
        title.appendChild(document.createTextNode(tok.name || 'Unnamed token'));
        var st = tokenStatus(tok);
        head.appendChild(title);
        head.appendChild(el('span', st.cls, st.label));
        row.appendChild(head);
        var meta = el('div', 'ztk-meta');
        meta.appendChild(el('span', 'ztk-chip', 'prefix ' + (tok.prefix || '')));
        (tok.scopes || []).forEach(function (sc) { meta.appendChild(el('span', 'ztk-chip is-muted', sc)); });
        row.appendChild(meta);
        var meta2 = el('div', 'ztk-meta');
        meta2.textContent = 'Last used: ' + fmtWhen(tok.last_used_at) + ' | Expires: ' + fmtWhen(tok.expires_at);
        row.appendChild(meta2);
        if (!tok.revoked_at) {
          var actions = el('div', 'ztk-actions');
          var rev = btn(state.revokeBusy[tok.id] ? 'Revoking...' : 'Revoke', 'pg-btn is-sm is-danger', function () { revokeToken(tok); });
          rev.disabled = !!state.revokeBusy[tok.id];
          actions.appendChild(rev);
          row.appendChild(actions);
        }
        list.appendChild(row);
      });
      card.appendChild(list);
    }
  }

  function ensureAccountCard() {
    var host = document.getElementById('pageAccount');
    if (!host) return;
    var grid = host.querySelector('.ui-grid');
    if (!grid) return;
    var card = document.getElementById('ztk-tokens-card');
    if (!card) {
      card = el('section', 'pg-card');
      card.id = 'ztk-tokens-card';
      var stacks = grid.querySelectorAll('.ui-stack');
      var parent = stacks.length ? stacks[stacks.length - 1] : grid;
      parent.appendChild(card);
      renderTokensCard();
      if (!state.tokensLoaded && !state.tokensLoading) loadTokens(false);
    }
    var cap = document.getElementById('ztk-account-capture-card');
    if (!cap) {
      cap = el('section', 'pg-card');
      cap.id = 'ztk-account-capture-card';
      var stacks2 = grid.querySelectorAll('.ui-stack');
      var parent2 = stacks2.length ? stacks2[stacks2.length - 1] : grid;
      parent2.appendChild(cap);
      appendCaptureContent(cap, 'account');
    }
  }

  /* ── Automations (Settings) ──────────────────────────────────────────── */
  function defaultHookEvents(events) {
    var picked = [];
    CORE_HOOK_EVENTS.forEach(function (name) { if (events.indexOf(name) >= 0) picked.push(name); });
    if (!picked.length) picked = events.slice(0, 4);
    return picked;
  }

  function loadHooks(force) {
    if (state.hooksLoading) return;
    if (state.hooksLoaded && !force) { renderAutomationsCard(); return; }
    state.hooksLoading = true;
    state.hooksError = '';
    renderAutomationsCard();
    ztkApi('/api/hooks', { method: 'GET', cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not load automations.'));
      state.hooks = Array.isArray(res.data.hooks) ? res.data.hooks : [];
      state.hookEvents = Array.isArray(res.data.events) ? res.data.events : [];
      if (state.hookFormEvents === null) state.hookFormEvents = defaultHookEvents(state.hookEvents);
      state.hooksLoaded = true;
    }).catch(function (e) {
      state.hooksError = (e && e.message) ? String(e.message) : 'Could not load automations.';
    }).then(function () {
      state.hooksLoading = false;
      renderAutomationsCard();
    });
  }

  function addHook() {
    if (state.addingHook) return;
    var url = String(state.hookFormUrl || '').trim();
    var events = (state.hookFormEvents || []).slice();
    if (!url) { state.addHookError = 'Enter a webhook URL first.'; renderAutomationsCard(); return; }
    if (!events.length) { state.addHookError = 'Select at least one event.'; renderAutomationsCard(); return; }
    state.addingHook = true;
    state.addHookError = '';
    renderAutomationsCard();
    ztkApi('/api/hooks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url, events: events, secret: String(state.hookFormSecret || '') })
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not add that endpoint.'));
      state.addingHook = false;
      state.hookFormUrl = '';
      state.hookFormSecret = '';
      state.hookFormEvents = defaultHookEvents(state.hookEvents);
      loadHooks(true);
    }).catch(function (e) {
      state.addingHook = false;
      state.addHookError = (e && e.message) ? String(e.message) : 'Could not add that endpoint.';
      renderAutomationsCard();
    });
  }

  function testHook(hook) {
    if (!hook || !hook.id || state.hookBusy[hook.id]) return;
    state.hookBusy[hook.id] = true;
    state.hookStatus[hook.id] = 'Sending test...';
    renderAutomationsCard();
    ztkApi('/api/hooks/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ webhook_id: hook.id })
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Test delivery failed.'));
      var delivered = !!(res.data && res.data.delivered);
      state.hookStatus[hook.id] = delivered ? 'Test delivered.' : 'Test failed: ' + String((res.data && res.data.result && res.data.result.error) || 'no response');
      state.hookBusy[hook.id] = false;
      renderAutomationsCard();
    }).catch(function (e) {
      state.hookBusy[hook.id] = false;
      state.hookStatus[hook.id] = 'Test failed: ' + ((e && e.message) ? String(e.message) : 'request failed');
      renderAutomationsCard();
    });
  }

  function toggleHook(hook) {
    if (!hook || !hook.id || state.hookBusy[hook.id]) return;
    state.hookBusy[hook.id] = true;
    state.hookStatus[hook.id] = hook.enabled ? 'Pausing...' : 'Enabling...';
    renderAutomationsCard();
    ztkApi('/api/hooks/' + encodeURIComponent(String(hook.id)), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !hook.enabled })
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not update that endpoint.'));
      state.hookBusy[hook.id] = false;
      state.hookStatus[hook.id] = hook.enabled ? 'Endpoint paused.' : 'Endpoint enabled.';
      loadHooks(true);
    }).catch(function (e) {
      state.hookBusy[hook.id] = false;
      state.hookStatus[hook.id] = 'Update failed: ' + ((e && e.message) ? String(e.message) : 'request failed');
      renderAutomationsCard();
    });
  }

  function deleteHook(hook) {
    if (!hook || !hook.id || state.hookBusy[hook.id]) return;
    if (!window.confirm('Delete this webhook endpoint? Its delivery history will also be removed.')) return;
    state.hookBusy[hook.id] = true;
    state.hookStatus[hook.id] = 'Deleting...';
    renderAutomationsCard();
    ztkApi('/api/hooks/' + encodeURIComponent(String(hook.id)), { method: 'DELETE' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not delete that endpoint.'));
      state.hookBusy[hook.id] = false;
      delete state.deliveries[hook.id];
      delete state.deliveriesOpen[hook.id];
      loadHooks(true);
    }).catch(function (e) {
      state.hookBusy[hook.id] = false;
      state.hookStatus[hook.id] = 'Delete failed: ' + ((e && e.message) ? String(e.message) : 'request failed');
      renderAutomationsCard();
    });
  }

  function loadDeliveries(hookId, force) {
    if (!hookId) return;
    if (state.deliveriesLoading[hookId]) return;
    if (state.deliveries[hookId] && !force) { renderAutomationsCard(); return; }
    state.deliveriesLoading[hookId] = true;
    state.deliveriesError[hookId] = '';
    renderAutomationsCard();
    ztkApi('/api/hooks/' + encodeURIComponent(String(hookId)) + '/deliveries?limit=50', {
      method: 'GET', cache: 'no-store'
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not load deliveries.'));
      state.deliveries[hookId] = Array.isArray(res.data.deliveries) ? res.data.deliveries : [];
    }).catch(function (e) {
      state.deliveriesError[hookId] = (e && e.message) ? String(e.message) : 'Could not load deliveries.';
    }).then(function () {
      state.deliveriesLoading[hookId] = false;
      renderAutomationsCard();
    });
  }

  function retryDelivery(delivery) {
    if (!delivery || !delivery.id || state.deliveryRetryBusy[delivery.id]) return;
    state.deliveryRetryBusy[delivery.id] = true;
    renderAutomationsCard();
    ztkApi('/api/hook_deliveries/' + encodeURIComponent(String(delivery.id)) + '/retry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not queue that retry.'));
      state.deliveryRetryBusy[delivery.id] = false;
      state.hookStatus[delivery.webhook_id] = 'Delivery #' + delivery.id + ' queued for retry.';
      loadDeliveries(delivery.webhook_id, true);
    }).catch(function (e) {
      state.deliveryRetryBusy[delivery.id] = false;
      state.hookStatus[delivery.webhook_id] = 'Retry failed: ' + ((e && e.message) ? String(e.message) : 'request failed');
      renderAutomationsCard();
    });
  }

  function renderDeliveriesBox(hook) {
    var hid = hook.id;
    var details = el('details', 'ztk-details');
    details.open = !!state.deliveriesOpen[hid];
    var summary = el('summary', '', 'Delivery log');
    details.appendChild(summary);
    details.addEventListener('toggle', function () {
      state.deliveriesOpen[hid] = !!details.open;
      if (details.open && !state.deliveries[hid] && !state.deliveriesLoading[hid]) loadDeliveries(hid, false);
    });
    var body = el('div', '');
    details.appendChild(body);
    var bar = el('div', 'ztk-actions');
    var refreshBtn = btn(state.deliveriesLoading[hid] ? 'Loading...' : 'Refresh log', 'pg-btn is-sm', function () { loadDeliveries(hid, true); });
    refreshBtn.disabled = !!state.deliveriesLoading[hid];
    bar.appendChild(refreshBtn);
    body.appendChild(bar);
    if (state.deliveriesError[hid]) {
      body.appendChild(el('div', 'ztk-live is-error', state.deliveriesError[hid]));
    } else if (state.deliveriesLoading[hid] && !state.deliveries[hid]) {
      body.appendChild(el('p', 'ztk-hint', 'Loading deliveries...'));
    } else if (!state.deliveries[hid] || !state.deliveries[hid].length) {
      body.appendChild(el('p', 'ztk-hint', 'No deliveries recorded for this endpoint yet.'));
    } else {
      state.deliveries[hid].forEach(function (d) {
        var row = el('div', 'ztk-delivery-row');
        var head = el('div', 'ztk-delivery-head');
        var title = el('span', 'ztk-row-title', (d.event_name || 'event') + ' #' + d.id);
        head.appendChild(title);
        var statusCls = d.status === 'delivered' ? 'ztk-chip is-good' : (d.status === 'pending' ? 'ztk-chip' : 'ztk-chip is-bad');
        head.appendChild(el('span', statusCls, String(d.status || 'pending')));
        row.appendChild(head);
        var bits = [];
        bits.push('HTTP ' + (d.http_status != null ? d.http_status : '-'));
        bits.push('Attempts ' + (d.attempts || 0) + '/' + (d.max_attempts || 5));
        if (d.next_attempt_at && d.status !== 'delivered') bits.push('Next retry ' + fmtWhen(d.next_attempt_at));
        bits.push('Created ' + fmtWhen(d.created_at));
        row.appendChild(el('div', 'ztk-meta', bits.join(' | ')));
        if (d.error) row.appendChild(el('div', 'ztk-meta', 'Error: ' + d.error));
        if (d.status !== 'delivered') {
          var acts = el('div', 'ztk-actions');
          var rb = btn(state.deliveryRetryBusy[d.id] ? 'Queueing...' : 'Retry', 'pg-btn is-sm', function () { retryDelivery(d); });
          rb.disabled = !!state.deliveryRetryBusy[d.id];
          acts.appendChild(rb);
          row.appendChild(acts);
        }
        body.appendChild(row);
      });
    }
    return details;
  }

  function renderAutomationsCard() {
    var card = document.getElementById('ztk-automations-card');
    if (!card) return;
    clear(card);
    card.appendChild(el('h2', 'pg-card-title', 'Automations'));
    card.appendChild(el('p', 'pg-card-sub', 'Send Zivo events to a webhook endpoint such as n8n, a Shortcut or a local script. Requests include an X-Zivo-Signature header when a secret is set.'));

    var live = makeLive('ztkHooksLive');
    var errText = state.addHookError || state.hooksError || '';
    live.className = 'ztk-live' + (errText ? ' is-error' : '');
    live.textContent = errText;
    card.appendChild(live);

    var form = el('div', 'ztk-section');
    form.appendChild(el('div', 'ztk-row-title', 'Add an endpoint'));
    var grid = el('div', 'ztk-form-grid');
    var urlField = el('label', 'ztk-field');
    urlField.appendChild(el('span', '', 'Endpoint URL'));
    var urlInput = document.createElement('input');
    urlInput.type = 'url';
    urlInput.id = 'ztkHookUrl';
    urlInput.placeholder = 'https://example.com/zivo-hook';
    urlInput.value = state.hookFormUrl;
    urlInput.addEventListener('input', function () { state.hookFormUrl = urlInput.value; });
    urlField.appendChild(urlInput);
    grid.appendChild(urlField);
    var secField = el('label', 'ztk-field');
    secField.appendChild(el('span', '', 'Secret (optional)'));
    var secInput = document.createElement('input');
    secInput.type = 'password';
    secInput.id = 'ztkHookSecret';
    secInput.autocomplete = 'new-password';
    secInput.placeholder = 'Used for HMAC signing';
    secInput.value = state.hookFormSecret;
    secInput.addEventListener('input', function () { state.hookFormSecret = secInput.value; });
    secField.appendChild(secInput);
    grid.appendChild(secField);
    form.appendChild(grid);
    form.appendChild(el('div', 'ztk-hint', 'Events'));
    var checks = el('div', 'ztk-checks');
    var events = state.hookEvents.length ? state.hookEvents : CORE_HOOK_EVENTS;
    if (state.hookFormEvents === null) state.hookFormEvents = defaultHookEvents(events);
    events.forEach(function (evName) {
      var lab = el('label', 'ztk-check');
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.value = evName;
      cb.checked = state.hookFormEvents.indexOf(evName) >= 0;
      cb.addEventListener('change', function () {
        if (cb.checked) {
          if (state.hookFormEvents.indexOf(evName) < 0) state.hookFormEvents.push(evName);
        } else {
          state.hookFormEvents = state.hookFormEvents.filter(function (x) { return x !== evName; });
        }
      });
      lab.appendChild(cb);
      lab.appendChild(el('span', '', evName));
      checks.appendChild(lab);
    });
    form.appendChild(checks);
    var addRow = el('div', 'ztk-actions');
    var addBtn = btn(state.addingHook ? 'Adding...' : 'Add endpoint', 'pg-btn is-sm is-primary', addHook);
    addBtn.disabled = !!state.addingHook;
    addRow.appendChild(addBtn);
    form.appendChild(addRow);
    card.appendChild(form);

    card.appendChild(el('div', 'ztk-row-title', 'Endpoints'));
    if (state.hooksLoading && !state.hooksLoaded) {
      card.appendChild(el('p', 'ztk-hint', 'Loading endpoints...'));
      return;
    }
    if (!state.hooks.length) {
      card.appendChild(el('p', 'ztk-hint', state.hooksLoaded ? 'No webhook endpoints yet.' : 'Endpoints unavailable.'));
      return;
    }
    state.hooks.forEach(function (hook) {
      var row = el('div', 'ztk-row');
      var head = el('div', 'ztk-row-head');
      var title = el('div', 'ztk-row-title', hook.url || ('Endpoint ' + hook.id));
      head.appendChild(title);
      var chips = el('div', '');
      chips.appendChild(el('span', 'ztk-chip ' + (hook.enabled ? 'is-good' : 'is-muted'), hook.enabled ? 'Enabled' : 'Paused'));
      if (hook.secret_set) chips.appendChild(el('span', 'ztk-chip', 'Secret set'));
      head.appendChild(chips);
      row.appendChild(head);
      row.appendChild(el('div', 'ztk-meta', 'Events: ' + ((hook.events && hook.events.length) ? hook.events.join(', ') : 'none')));
      if (state.hookStatus[hook.id]) {
        var st = el('div', 'ztk-live', state.hookStatus[hook.id]);
        row.appendChild(st);
      }
      var actions = el('div', 'ztk-actions');
      var busy = !!state.hookBusy[hook.id];
      var testBtn = btn(busy ? 'Working...' : 'Test', 'pg-btn is-sm', function () { testHook(hook); });
      testBtn.disabled = busy;
      var togBtn = btn(hook.enabled ? 'Pause' : 'Enable', 'pg-btn is-sm', function () { toggleHook(hook); });
      togBtn.disabled = busy;
      var delBtn = btn('Delete', 'pg-btn is-sm is-danger', function () { deleteHook(hook); });
      delBtn.disabled = busy;
      actions.appendChild(testBtn);
      actions.appendChild(togBtn);
      actions.appendChild(delBtn);
      row.appendChild(actions);
      row.appendChild(renderDeliveriesBox(hook));
      card.appendChild(row);
    });
  }

  function ensureAutomationsCard() {
    var host = document.getElementById('pageSettings');
    if (!host) return;
    var grid = host.querySelector('.set-grid');
    if (!grid) return;
    var card = document.getElementById('ztk-automations-card');
    if (!card) {
      card = el('section', 'pg-card set-card-wide');
      card.id = 'ztk-automations-card';
      grid.appendChild(card);
      renderAutomationsCard();
      if (!state.hooksLoaded && !state.hooksLoading) loadHooks(false);
    }
  }

  /* ── Capture bookmarklet (Help and Account) ──────────────────────────── */
  function appendCaptureContent(card, key) {
    clear(card);
    card.appendChild(el('h2', 'pg-card-title', 'Capture to Zivo'));
    card.appendChild(el('p', 'pg-card-sub', 'Save a page you are reading to Zivo as a study prompt. Add the bookmarklet to your bookmarks bar or share a link with /?capture=.'));
    var row = el('div', 'ztk-bookmarklet-row');
    var link = el('a', 'ztk-bookmarklet-link', 'Capture to Zivo');
    link.href = BOOKMARKLET;
    link.title = 'Drag this link to your bookmarks bar, or click to copy';
    link.setAttribute('draggable', 'true');
    var statusId = 'ztkCaptureStatus-' + key;
    link.addEventListener('click', function (ev) {
      ev.preventDefault();
      copyText(BOOKMARKLET, document.getElementById(statusId), 'Bookmarklet copied.');
    });
    row.appendChild(link);
    row.appendChild(btn('Copy bookmarklet', 'pg-btn is-sm', function () {
      copyText(BOOKMARKLET, document.getElementById(statusId), 'Bookmarklet copied.');
    }));
    card.appendChild(row);
    var status = el('div', 'ztk-live');
    status.id = statusId;
    status.setAttribute('aria-live', 'polite');
    card.appendChild(status);
    card.appendChild(el('p', 'ztk-hint', 'Drag the link to your bookmarks bar, or copy it. On another page, clicking it opens Zivo with that page link and title ready in the message box. Nothing is sent until you press Send.'));
    card.appendChild(el('pre', 'ztk-code', BOOKMARKLET));
  }

  function ensureHelpCaptureCard() {
    var host = document.getElementById('pageHelp');
    if (!host) return;
    var grid = host.querySelector('.help-grid');
    if (!grid) return;
    var card = document.getElementById('ztk-help-capture-card');
    if (!card) {
      card = el('section', 'pg-card');
      card.id = 'ztk-help-capture-card';
      grid.appendChild(card);
      appendCaptureContent(card, 'help');
    }
  }

  function showCaptureBanner(message, isError) {
    try {
      var banner = document.getElementById('ztk-capture-banner');
      if (!banner) {
        banner = el('div', 'ztk-capture-banner');
        banner.id = 'ztk-capture-banner';
        banner.setAttribute('role', 'status');
        (document.body || document.documentElement).appendChild(banner);
      }
      clear(banner);
      banner.className = 'ztk-capture-banner' + (isError ? ' is-error' : '');
      var msg = el('span', '', message);
      var close = btn('Dismiss', '', function () {
        if (banner && banner.parentNode) banner.parentNode.removeChild(banner);
      });
      banner.appendChild(msg);
      banner.appendChild(close);
    } catch (e) {}
  }

  function cleanCaptureQuery() {
    try {
      var u = new URL(location.href);
      u.searchParams.delete('capture');
      u.searchParams.delete('title');
      var next = u.pathname + (u.search || '') + (u.hash || '');
      if (next !== (location.pathname + location.search + location.hash)) history.replaceState(history.state, '', next);
    } catch (e) {}
  }

  function initCaptureFallback() {
    try {
      var params;
      try { params = new URLSearchParams(location.search || ''); } catch (e) { return; }
      var isSharePath = location.pathname === '/share';
      if (!params.has('capture') && !isSharePath) return;
      function cleanQueryDelayed() { try { cleanCaptureQuery(); } catch (e) {} }
      function cleanAll() {
        try {
          var p = new URLSearchParams(location.search || '');
          p.delete('capture'); p.delete('title'); p.delete('text'); p.delete('url');
          var qs = p.toString();
          var next = (location.pathname === '/share' ? '/' : location.pathname) + (qs ? ('?' + qs) : '') + (location.hash || '');
          history.replaceState(history.state, '', next);
        } catch (e) {}
      }
      function showBanner(msg, isErr) { try { showCaptureBanner(msg, !!isErr); } catch (e) {} }
      function applyCaptureText(text, fileBlobs) {
        var tries = 0;
        function apply() {
          var input = document.getElementById('input');
          if (!input) {
            tries += 1;
            if (tries < 80) setTimeout(apply, 150);
            return;
          }
          try {
            if (text) {
              var existing = String(input.value || '');
              if (!existing.trim()) input.value = text;
              else input.value = existing.replace(/\s+$/, '') + '\n\n' + text;
              try { input.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
              try { input.focus(); } catch (e) {}
              try {
                if (typeof input.setSelectionRange === 'function') input.setSelectionRange(input.value.length, input.value.length);
              } catch (e) {}
            }
            var files = fileBlobs || [];
            if (files.length && window.ZivoUpload && typeof window.ZivoUpload.addFiles === 'function') {
              Promise.resolve(window.ZivoUpload.addFiles(files)).catch(function () {});
            }
          } catch (e) {}
          showBanner(files.length ? ('Captured ' + files.length + ' file' + (files.length === 1 ? '' : 's') + (text ? ' and text' : '') + ' into Zivo. Review before sending.') : 'Captured link added to the message box. Review it before sending.', false);
          cleanAll();
        }
        apply();
      }
      var capRaw = String(params.get('capture') || '').replace(/[\u0000-\u001f\u007f]+/g, '').trim();
      var shareUrl = isSharePath ? String(params.get('url') || '').trim() : '';
      var rawUrl = shareUrl || capRaw;
      var rawTitle = String(params.get('title') || '').replace(/[\u0000-\u001f\u007f]+/g, ' ').replace(/\s+/g, ' ').trim();
      var extraText = isSharePath ? String(params.get('text') || '').replace(/[\u0000-\u001f\u007f]+/g, ' ').trim().slice(0, 8000) : '';
      var valid = false;
      if (rawUrl && rawUrl.length <= 12000) {
        try {
          var parsed = new URL(rawUrl);
          valid = parsed.protocol === 'http:' || parsed.protocol === 'https:';
        } catch (e) { valid = false; }
      }
      if (!valid) {
        if (extraText) {
          applyCaptureText((rawTitle ? rawTitle + '\n' : '') + extraText, []);
          return;
        }
        showBanner('Capture link ignored: only http and https links can be added.', true);
        cleanAll();
        return;
      }
      var title = rawTitle.slice(0, 300);
      var text = [title, extraText, rawUrl].filter(Boolean).join('\n');
      if (text.length > 12000) text = text.slice(0, 12000);
      applyCaptureText(text, []);
    } catch (e) {}
  }

  /* ── Busy times (Plan) ───────────────────────────────────────────────── */
  function loadBusy(force) {
    if (state.busyLoading) return;
    if (state.busyLoaded && !force) { renderBusyCard(); return; }
    state.busyLoading = true;
    state.busyError = '';
    renderBusyCard();
    ztkApi('/api/calendar/busy?days=30', { method: 'GET', cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not load busy times.'));
      state.busyBlocks = Array.isArray(res.data.blocks) ? res.data.blocks : [];
      state.busyCount = Number(res.data.count != null ? res.data.count : state.busyBlocks.length) || 0;
      state.busyLoaded = true;
    }).catch(function (e) {
      state.busyError = (e && e.message) ? String(e.message) : 'Could not load busy times.';
      state.busyLoaded = true;
    }).then(function () {
      state.busyLoading = false;
      renderBusyCard();
    });
  }

  function loadNextDeadline() {
    if (state.nextDeadline !== undefined || state.nextDeadlineLoading) return;
    state.nextDeadlineLoading = true;
    ztkApi('/api/plan', { method: 'GET', cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error('plan unavailable');
      var events = Array.isArray(res.data.lms_events) ? res.data.lms_events : [];
      var now = Date.now();
      var upcoming = events.filter(function (ev) {
        var t = ev && (ev.starts_at || ev.ends_at);
        var ms = t ? new Date(t).getTime() : NaN;
        return !isNaN(ms) && ms >= now;
      }).sort(function (a, b) {
        return new Date(a.starts_at || a.ends_at).getTime() - new Date(b.starts_at || b.ends_at).getTime();
      });
      state.nextDeadline = upcoming.length ? upcoming[0] : null;
    }).catch(function () {
      state.nextDeadline = null;
    }).then(function () {
      state.nextDeadlineLoading = false;
      renderBusyCard();
    });
  }

  function submitBusyIcs(text) {
    if (state.busyImporting) return;
    if (!text || !String(text).trim()) {
      state.busyStatus = 'Choose an .ics file or paste calendar text first.';
      state.busyStatusError = true;
      renderBusyCard();
      return;
    }
    var size = 0;
    try { size = new Blob([String(text)]).size; } catch (e) { size = String(text).length; }
    if (size > MAX_BUSY_BYTES) {
      state.busyStatus = 'ICS calendar is too large (400 KB max).';
      state.busyStatusError = true;
      renderBusyCard();
      return;
    }
    state.busyImporting = true;
    state.busyStatus = 'Importing busy times...';
    state.busyStatusError = false;
    renderBusyCard();
    ztkApi('/api/calendar/busy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ics: String(text) })
    }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not import that calendar.'));
      var n = Number(res.data && res.data.imported) || 0;
      state.busyImporting = false;
      state.busyPaste = '';
      state.busyFile = null;
      state.busyStatus = 'Imported ' + n + ' busy block' + (n === 1 ? '' : 's') + '.';
      state.busyStatusError = false;
      state.busyLoaded = false;
      loadBusy(true);
    }).catch(function (e) {
      state.busyImporting = false;
      state.busyStatus = (e && e.message) ? String(e.message) : 'Could not import that calendar.';
      state.busyStatusError = true;
      renderBusyCard();
    });
  }

  function clearBusy() {
    if (state.busyClearing) return;
    if (!window.confirm('Clear all busy times from this workspace?')) return;
    state.busyClearing = true;
    state.busyStatus = 'Clearing...';
    state.busyStatusError = false;
    renderBusyCard();
    ztkApi('/api/calendar/busy', { method: 'DELETE' }).then(function (res) {
      if (!res.ok) throw new Error(ztkErr(res, 'Could not clear busy times.'));
      state.busyClearing = false;
      state.busyBlocks = [];
      state.busyCount = 0;
      state.busyStatus = 'Busy times cleared.';
      state.busyStatusError = false;
      state.busyLoaded = true;
      renderBusyCard();
    }).catch(function (e) {
      state.busyClearing = false;
      state.busyStatus = (e && e.message) ? String(e.message) : 'Could not clear busy times.';
      state.busyStatusError = true;
      renderBusyCard();
    });
  }

  function readFileText(file) {
    if (file && typeof file.text === 'function') return file.text();
    return new Promise(function (resolve, reject) {
      try {
        var reader = new FileReader();
        reader.onload = function () { resolve(String(reader.result || '')); };
        reader.onerror = function () { reject(new Error('Could not read that file.')); };
        reader.readAsText(file);
      } catch (e) { reject(e); }
    });
  }

  function renderBusyCard() {
    var card = document.getElementById('ztk-busy-card');
    if (!card) return;
    clear(card);
    card.appendChild(el('h2', 'pg-card-title', 'Busy times'));
    card.appendChild(el('p', 'pg-card-sub', 'Import an .ics calendar to keep study blocks away from classes and work. Only start and end times are stored, never event titles.'));

    if (state.nextDeadline !== undefined) {
      if (state.nextDeadline) {
        card.appendChild(el('div', 'ztk-meta', 'Next deadline: ' + (state.nextDeadline.title || 'Deadline') + ' - ' + fmtWhen(state.nextDeadline.starts_at || state.nextDeadline.ends_at)));
      } else {
        card.appendChild(el('div', 'ztk-meta', 'Next deadline: none imported in the coming weeks.'));
      }
    }

    var live = makeLive('ztkBusyLive');
    var errText = state.busyStatusError ? state.busyStatus : (state.busyError || '');
    live.className = 'ztk-live' + (errText ? ' is-error' : (state.busyStatus ? ' is-ok' : ''));
    live.textContent = errText || (!state.busyStatusError ? state.busyStatus : '');
    card.appendChild(live);

    var importBox = el('div', 'ztk-section');
    var fileField = el('label', 'ztk-field');
    fileField.appendChild(el('span', '', 'Upload .ics file'));
    var fileInput = document.createElement('input');
    fileInput.type = 'file';
    fileInput.id = 'ztkBusyFile';
    fileInput.accept = '.ics,text/calendar';
    fileInput.addEventListener('change', function () {
      state.busyFile = (fileInput.files && fileInput.files[0]) ? fileInput.files[0] : null;
    });
    fileField.appendChild(fileInput);
    if (state.busyFile) fileField.appendChild(el('span', 'ztk-hint', 'Selected: ' + (state.busyFile.name || 'calendar.ics')));
    importBox.appendChild(fileField);
    var pasteField = el('label', 'ztk-field');
    pasteField.appendChild(el('span', '', 'Or paste calendar text'));
    var ta = document.createElement('textarea');
    ta.id = 'ztkBusyPaste';
    ta.className = 'ztk-textarea';
    ta.placeholder = 'BEGIN:VCALENDAR ...';
    ta.value = state.busyPaste;
    ta.addEventListener('input', function () { state.busyPaste = ta.value; });
    pasteField.appendChild(ta);
    importBox.appendChild(pasteField);
    var actions = el('div', 'ztk-actions');
    var importBtn = btn(state.busyImporting ? 'Importing...' : 'Import busy times', 'pg-btn is-sm is-primary', function () {
      if (state.busyImporting) return;
      var file = state.busyFile || (fileInput.files && fileInput.files[0]);
      if (file) {
        readFileText(file).then(function (text) { submitBusyIcs(text); }).catch(function (e) {
          state.busyStatus = (e && e.message) ? String(e.message) : 'Could not read that file.';
          state.busyStatusError = true;
          renderBusyCard();
        });
      } else {
        submitBusyIcs(ta.value);
      }
    });
    importBtn.id = 'ztkBusyImportBtn';
    importBtn.disabled = !!state.busyImporting;
    actions.appendChild(importBtn);
    importBox.appendChild(actions);
    card.appendChild(importBox);

    var listBox = el('div', 'ztk-section');
    var head = el('div', 'ztk-row-head');
    head.appendChild(el('div', 'ztk-row-title', 'Imported busy blocks'));
    var countText = state.busyLoading && !state.busyLoaded ? 'Loading...' : (state.busyCount + ' in the next 30 days');
    head.appendChild(el('span', 'ztk-chip is-muted', countText));
    listBox.appendChild(head);
    if (state.busyBlocks.length) {
      var shown = state.busyBlocks.slice(0, 6);
      shown.forEach(function (block) {
        listBox.appendChild(el('div', 'ztk-meta', fmtBlockTime(block)));
      });
      if (state.busyBlocks.length > shown.length) {
        listBox.appendChild(el('div', 'ztk-hint', '+' + (state.busyBlocks.length - shown.length) + ' more'));
      }
    } else if (state.busyLoaded && !state.busyLoading) {
      listBox.appendChild(el('p', 'ztk-hint', 'No busy blocks in the next 30 days.'));
    }
    var listActions = el('div', 'ztk-actions');
    var refreshBtn = btn('Refresh', 'pg-btn is-sm', function () { loadBusy(true); });
    refreshBtn.disabled = !!state.busyLoading;
    listActions.appendChild(refreshBtn);
    var clearBtn = btn(state.busyClearing ? 'Clearing...' : 'Clear busy times', 'pg-btn is-sm is-danger', clearBusy);
    clearBtn.disabled = !!state.busyClearing;
    listActions.appendChild(clearBtn);
    listBox.appendChild(listActions);
    card.appendChild(listBox);
  }

  function ensureBusyCard() {
    var host = document.getElementById('pagePlan');
    if (!host) return;
    var grid = host.querySelector('.plan-grid');
    if (!grid) return;
    var card = document.getElementById('ztk-busy-card');
    if (!card) {
      card = el('section', 'pg-card');
      card.id = 'ztk-busy-card';
      var stacks = grid.querySelectorAll('.ui-stack');
      var parent = stacks.length ? stacks[stacks.length - 1] : grid;
      parent.appendChild(card);
      renderBusyCard();
      if (!state.busyLoaded && !state.busyLoading) loadBusy(false);
      loadNextDeadline();
    }
  }

  /* ── page wrappers ───────────────────────────────────────────────────── */
  function wrapGlobal(name, after, before) {
    var orig = window[name];
    if (typeof orig !== 'function') return false;
    if (orig.__ztkWrappedByG) return true;
    var wrapped = function () {
      if (before) { try { before.apply(this, arguments); } catch (e) {} }
      var result = orig.apply(this, arguments);
      if (after) { try { after.apply(this, arguments); } catch (e) { try { console.warn('[integrations]', e); } catch (e2) {} } }
      return result;
    };
    wrapped.__ztkWrappedByG = true;
    window[name] = wrapped;
    return true;
  }

  function installWrappers() {
    wrapGlobal('renderAccountPage', ensureAccountCard);
    wrapGlobal('renderSettingsPage', ensureAutomationsCard);
    wrapGlobal('renderHelpPage', ensureHelpCaptureCard);
    wrapGlobal('renderPlanPage', ensureBusyCard);
    wrapGlobal('navigatePage', null, function (page) {
      if (page !== 'account') clearReveal();
    });
  }

  function boot() {
    try { injectCss(); } catch (e) {}
    try { installWrappers(); } catch (e) {}
    try {
      window.addEventListener('pagehide', clearReveal);
      window.addEventListener('beforeunload', clearReveal);
    } catch (e) {}
    try {
      if (window.MutationObserver && document.body) {
        var lastPage = document.body.dataset ? document.body.dataset.page : '';
        var obs = new MutationObserver(function () {
          try {
            var page = document.body && document.body.dataset ? document.body.dataset.page : '';
            if (page !== lastPage) {
              if (lastPage === 'account' && page !== 'account') clearReveal();
              lastPage = page;
            }
          } catch (e) {}
        });
        obs.observe(document.body, { attributes: true, attributeFilter: ['data-page'] });
      }
    } catch (e) {}
    try { initCaptureFallback(); } catch (e) {}
    try {
      if (document.body && document.body.dataset && document.body.dataset.page === 'account') ensureAccountCard();
    } catch (e) {}
  }

  var installTries = 0;
  function waitForGlobals() {
    try {
      if (typeof window.renderAccountPage === 'function' && typeof window.renderSettingsPage === 'function'
          && typeof window.renderHelpPage === 'function' && typeof window.renderPlanPage === 'function'
          && typeof window.navigatePage === 'function') {
        boot();
        return;
      }
    } catch (e) {}
    installTries += 1;
    if (installTries < 80) setTimeout(waitForGlobals, 150);
    else boot();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', waitForGlobals);
  } else {
    waitForGlobals();
  }
})();
