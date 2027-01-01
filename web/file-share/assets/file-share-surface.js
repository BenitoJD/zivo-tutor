/* Shared browser behaviour for the standalone Zivo File share surface at
   /file-share/: appearance control (zivo-theme) and the mobile menu. */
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
    Array.prototype.forEach.call(document.querySelectorAll('[data-file-share-theme-toggle]'), function (btn) {
      var name = 'Appearance: ' + label(pref);
      btn.setAttribute('aria-label', name);
      btn.title = name;
      Array.prototype.forEach.call(btn.querySelectorAll('[data-file-share-theme-label]'), function (text) {
        text.textContent = label(pref);
      });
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
    Array.prototype.forEach.call(document.querySelectorAll('[data-file-share-theme-toggle]'), function (btn) {
      btn.addEventListener('click', cycleTheme);
    });
    if (media && typeof media.addEventListener === 'function') {
      media.addEventListener('change', function () { if (readPref() === 'auto') syncTheme('auto'); });
    }
  }

  function initMenu() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-file-share-menu-toggle]'), function (btn) {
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

  /* Apply the saved theme before first paint when loaded synchronously in head. */
  syncTheme(readPref());

  function boot() {
    initTheme();
    initMenu();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
