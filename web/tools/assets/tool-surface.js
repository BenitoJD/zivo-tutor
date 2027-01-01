/* Shared browser behaviour for standalone Zivo tool surfaces:
   appearance control (zivo-theme), mobile menu, account chip, toast, API error
   helpers, compact page header helper and module boot hooks. */
(function () {
  'use strict';

  var THEME_KEY = 'zivo-theme';
  var ORDER = ['auto', 'light', 'dark'];
  var media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function readPref() {
    try {
      var v = localStorage.getItem(THEME_KEY);
      return ORDER.indexOf(v) >= 0 ? v : 'auto';
    } catch (e) { return 'auto'; }
  }
  function label(pref) { return pref === 'light' ? 'Light' : pref === 'dark' ? 'Dark' : 'Auto'; }
  function resolved(pref) {
    if (pref === 'light') return 'light';
    if (pref === 'dark') return 'dark';
    return media && media.matches ? 'dark' : 'light';
  }
  function syncEmbeds(pref) {
    Array.prototype.forEach.call(document.querySelectorAll('iframe.tool-embed-frame'), function (frame) {
      try {
        if (frame.contentWindow) frame.contentWindow.postMessage({ type: 'zivo-theme-sync', pref: pref }, window.location.origin);
      } catch (e) {}
    });
  }
  function syncTheme(pref) {
    var theme = resolved(pref);
    var root = document.documentElement;
    root.dataset.themePref = pref;
    root.dataset.theme = theme;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#111310' : '#f6f5f0');
    Array.prototype.forEach.call(document.querySelectorAll('[data-tool-theme-toggle]'), function (btn) {
      var name = 'Appearance: ' + label(pref);
      btn.setAttribute('aria-label', name);
      btn.title = name;
      Array.prototype.forEach.call(btn.querySelectorAll('[data-tool-theme-label]'), function (text) {
        text.textContent = label(pref);
      });
    });
    syncEmbeds(pref);
  }
  function cycleTheme() {
    var current = readPref();
    var next = ORDER[(ORDER.indexOf(current) + 1) % ORDER.length];
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
    syncTheme(next);
  }
  function initTheme() {
    syncTheme(readPref());
    Array.prototype.forEach.call(document.querySelectorAll('[data-tool-theme-toggle]'), function (btn) {
      if (btn.dataset.toolThemeBound === '1') return;
      btn.dataset.toolThemeBound = '1';
      btn.addEventListener('click', cycleTheme);
    });
    if (media && typeof media.addEventListener === 'function') {
      media.addEventListener('change', function () { if (readPref() === 'auto') syncTheme('auto'); });
    }
  }

  if (typeof window.toast !== 'function') {
    var toastTimer = 0;
    window.toast = function (msg) {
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
      clearTimeout(toastTimer);
      toastTimer = setTimeout(function () { t.classList.remove('show'); }, 4200);
    };
  }
  if (typeof window.apiErr !== 'function') {
    window.apiErr = function (res, fallback) {
      return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
    };
  }
  if (typeof window.apiErrText !== 'function') {
    window.apiErrText = function (res, fallback) {
      return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
    };
  }
  if (typeof window.apiJson !== 'function') {
    window.apiJson = function (url, opts) {
      return fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, opts || {})).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          return { ok: r.ok, data: d || {} };
        });
      }).catch(function () { return { ok: false, data: {} }; });
    };
  }

  window.ZIVO_TOOL_ART = window.ZIVO_TOOL_ART || {
    tutor: '/site/assets/tools/tutor.webp',
    today: '/site/assets/tools/today.svg',
    review: '/site/assets/tools/review.webp',
    notes: '/site/assets/tools/notes.svg',
    audiobooks: '/site/assets/tools/audiobooks.svg',
    diagrams: '/site/assets/tools/diagrams.webp',
    numbers: '/site/assets/tools/numbers.webp',
    library: '/site/assets/tools/library.webp',
    sources: '/site/assets/tools/sources.webp',
    practice: '/site/assets/tools/practice.webp',
    plan: '/site/assets/tools/plan.webp',
    progress: '/site/assets/tools/progress.webp',
    jobs: '/site/assets/tools/jobs.webp',
    vocabulary: '/site/assets/tools/vocabulary.svg',
    fileshare: '/site/assets/tools/fileshare.svg',
    writing: '/site/assets/tools/writing.svg',
    speaking: '/site/assets/tools/speaking.svg',
    profile: '/site/assets/tools/profile.svg',
    account: '/site/assets/tools/account.svg',
    settings: '/site/assets/tools/settings.svg',
    help: '/site/assets/tools/help.svg',
    shortcuts: '/site/assets/tools/shortcuts.svg',
    explore: '/site/assets/tools/explore.webp'
  };

  if (typeof window.pageHeader !== 'function') {
    window.pageHeader = function (iconName, kicker, title, sub, actions) {
      var artSrc = iconName && window.ZIVO_TOOL_ART && window.ZIVO_TOOL_ART[iconName];
      var head = document.createElement('header');
      head.className = 'page-head' + (artSrc ? ' has-art' : '');
      var main = document.createElement('div');
      main.className = 'page-head-main';
      if (artSrc) {
        var art = document.createElement('span');
        art.className = 'page-head-art';
        art.setAttribute('aria-hidden', 'true');
        var img = document.createElement('img');
        img.src = artSrc;
        img.alt = '';
        img.decoding = 'async';
        art.appendChild(img);
        main.appendChild(art);
      }
      var text = document.createElement('div');
      text.className = 'page-head-text';
      if (kicker) {
        var k = document.createElement('div');
        k.className = 'page-kicker';
        k.textContent = String(kicker);
        text.appendChild(k);
      }
      var h1 = document.createElement('h1');
      h1.className = 'page-title';
      h1.textContent = String(title || '');
      text.appendChild(h1);
      if (sub) {
        var p = document.createElement('p');
        p.className = 'page-sub';
        p.textContent = String(sub);
        text.appendChild(p);
      }
      main.appendChild(text);
      head.appendChild(main);
      if (actions && actions.length) {
        var row = document.createElement('div');
        row.className = 'page-actions';
        actions.forEach(function (a) {
          if (!a) return;
          var b = document.createElement('button');
          b.type = 'button';
          b.className = a.cls || 'pg-btn';
          if (a.id) b.id = a.id;
          b.setAttribute('aria-label', a.ariaLabel || a.label || '');
          if (a.title) b.title = a.title;
          if (a.disabled) b.disabled = true;
          b.appendChild(document.createTextNode(String(a.label || '')));
          if (typeof a.onClick === 'function') b.addEventListener('click', a.onClick);
          row.appendChild(b);
        });
        head.appendChild(row);
      }
      return head;
    };
  }

  function initAccount() {
    var slot = document.querySelector('[data-tool-account]');
    if (!slot || typeof window.fetch !== 'function') return;
    window.fetch('/api/auth/me', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (!data || !data.auth_enabled) { slot.hidden = true; return; }
        slot.hidden = false;
        slot.textContent = '';
        var user = data.authenticated && data.user ? data.user : null;
        var name = user ? String(user.name || user.email || '').trim() : '';
        var initial = name ? name.charAt(0).toUpperCase() : (user ? 'Z' : 'G');
        var avatar = document.createElement('span');
        avatar.className = 'tool-avatar' + (user ? '' : ' is-guest');
        avatar.setAttribute('aria-hidden', 'true');
        avatar.textContent = initial;
        slot.appendChild(avatar);
        var nm = document.createElement('span');
        nm.className = 'tool-account-name';
        nm.textContent = user ? (name || 'Signed in') : 'Guest';
        slot.appendChild(nm);
        var rule = document.createElement('span');
        rule.className = 'tool-account-rule';
        rule.setAttribute('aria-hidden', 'true');
        slot.appendChild(rule);
        var link = document.createElement('a');
        link.className = 'tool-account-link';
        if (user) {
          link.href = '/api/auth/logout';
          link.textContent = 'Sign out';
        } else {
          link.href = '/login?next=' + encodeURIComponent(location.pathname || '/');
          link.textContent = 'Sign in';
        }
        slot.appendChild(link);
      })
      .catch(function () { slot.hidden = true; });
  }

  function initMenu() {
    Array.prototype.forEach.call(document.querySelectorAll('iframe.tool-embed-frame'), function (frame) {
      frame.addEventListener('load', function () { syncTheme(readPref()); });
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-tool-menu-toggle]'), function (btn) {
      var id = btn.getAttribute('aria-controls');
      var panel = id ? document.getElementById(id) : null;
      if (!panel) return;
      function setOpen(open) {
        panel.classList.toggle('is-open', open);
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        btn.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
      }
      if (btn.dataset.toolMenuBound === '1') return;
      btn.dataset.toolMenuBound = '1';
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        setOpen(!panel.classList.contains('is-open'));
      });
      Array.prototype.forEach.call(panel.querySelectorAll('a'), function (link) {
        link.addEventListener('click', function () { setOpen(false); });
      });
      document.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape' && panel.classList.contains('is-open')) { setOpen(false); btn.focus(); }
      });
      document.addEventListener('click', function (ev) {
        if (!panel.classList.contains('is-open')) return;
        if (panel.contains(ev.target) || btn.contains(ev.target)) return;
        setOpen(false);
      });
    });
  }

  function bootModules() {
    var surface = document.body ? document.body.getAttribute('data-surface') : '';
    if (surface === 'numbers' && window.ZivoNumbers && typeof window.ZivoNumbers.load === 'function') {
      try { window.ZivoNumbers.load(); } catch (e) {}
    }
    if (surface === 'whiteboard' && window.ZivoWhiteboard && typeof window.ZivoWhiteboard.open === 'function') {
      try { window.ZivoWhiteboard.open({ subject: 'general', question: '' }); } catch (e) {}
    }
  }

  /* Apply saved theme before first paint when this file loads in head. */
  syncTheme(readPref());

  function boot() {
    initTheme();
    initAccount();
    initMenu();
    bootModules();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
  if (document.readyState === 'loading') document.addEventListener('load', bootModules);
})();
