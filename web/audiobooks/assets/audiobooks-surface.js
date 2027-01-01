/* Shared browser behaviour for the standalone Zivo Audiobooks surface at
   /audiobooks/: appearance control, mobile menu, account chip, toast and the
   compact page header helper used by audiobooks.js outside the workspace. */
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
  function syncTheme(pref) {
    var theme = resolved(pref);
    var root = document.documentElement;
    root.dataset.themePref = pref;
    root.dataset.theme = theme;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#111310' : '#f6f5f0');
    var buttons = document.querySelectorAll('[data-audiobooks-theme-toggle]');
    var name = 'Appearance: ' + label(pref);
    Array.prototype.forEach.call(buttons, function (btn) {
      btn.setAttribute('aria-label', name);
      btn.title = name;
      var text = btn.querySelector('[data-audiobooks-theme-label]');
      if (text) text.textContent = label(pref);
    });
  }
  function cycleTheme() {
    var current = readPref();
    var next = ORDER[(ORDER.indexOf(current) + 1) % ORDER.length];
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
    syncTheme(next);
  }
  function initTheme() {
    syncTheme(readPref());
    Array.prototype.forEach.call(document.querySelectorAll('[data-audiobooks-theme-toggle]'), function (btn) {
      btn.addEventListener('click', cycleTheme);
    });
    if (media && typeof media.addEventListener === 'function') {
      media.addEventListener('change', function () { if (readPref() === 'auto') syncTheme('auto'); });
    }
  }

  /* Toast and API error helpers for the standalone shell. audiobooks.js reuses
     these globals when they exist. */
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

  /* Compact page header helper so audiobooks.js renders its title and actions
     without the workspace sidebar or topbar helpers. */
  if (typeof window.pageHeader !== 'function') {
    window.ZIVO_TOOL_ART = Object.assign(window.ZIVO_TOOL_ART || {}, {
      audiobooks: '/site/assets/tools/audiobooks.svg'
    });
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
    var slot = document.querySelector('[data-audiobooks-account]');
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
        avatar.className = 'ab-avatar' + (user ? '' : ' is-guest');
        avatar.setAttribute('aria-hidden', 'true');
        avatar.textContent = initial;
        slot.appendChild(avatar);
        if (user) {
          if (name) {
            var nm = document.createElement('span');
            nm.className = 'ab-account-name';
            nm.textContent = name;
            slot.appendChild(nm);
          }
          var rule = document.createElement('span');
          rule.className = 'ab-account-rule';
          rule.setAttribute('aria-hidden', 'true');
          slot.appendChild(rule);
          var out = document.createElement('a');
          out.className = 'ab-account-link';
          out.href = '/api/auth/logout';
          out.textContent = 'Sign out';
          slot.appendChild(out);
        } else {
          var nm2 = document.createElement('span');
          nm2.className = 'ab-account-name';
          nm2.textContent = 'Guest';
          slot.appendChild(nm2);
          var rule2 = document.createElement('span');
          rule2.className = 'ab-account-rule';
          rule2.setAttribute('aria-hidden', 'true');
          slot.appendChild(rule2);
          var signIn = document.createElement('a');
          signIn.className = 'ab-account-link';
          signIn.href = '/login?next=%2Faudiobooks%2F';
          signIn.textContent = 'Sign in';
          slot.appendChild(signIn);
        }
      })
      .catch(function () { slot.hidden = true; });
  }

  function initRefresh() {
    var btn = document.getElementById('abRefreshTopBtn');
    if (!btn) return;
    btn.addEventListener('click', function () {
      if (window.ZivoAudiobooks && typeof window.ZivoAudiobooks.load === 'function') window.ZivoAudiobooks.load();
    });
  }

  function initMenu() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-audiobooks-menu-toggle]'), function (btn) {
      var id = btn.getAttribute('aria-controls');
      var panel = id ? document.getElementById(id) : null;
      if (!panel) return;
      function setOpen(open) {
        panel.classList.toggle('is-open', open);
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        btn.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
      }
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

  syncTheme(readPref());

  function boot() {
    initTheme();
    initAccount();
    initRefresh();
    initMenu();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
