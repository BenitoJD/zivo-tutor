/* ZivoI18n: tiny runtime locale bundle loader + DOM applier.
 * Locale JSON bundles live in /locales/<code>.json. Elements opt in with
 * data-i18n (text), data-i18n-placeholder and data-i18n-aria. Sets html lang/dir
 * (RTL-safe hooks for ar/he/fa/ur) and dispatches zivo-i18n-ready on load. */
(function () {
  'use strict';
  var LANGUAGES = [
    { code: 'en', label: 'English', dir: 'ltr' },
    { code: 'hi', label: 'हिन्दी', dir: 'ltr' },
    { code: 'mr', label: 'मराठी', dir: 'ltr' },
    { code: 'es', label: 'Español', dir: 'ltr' }
  ];
  var RTL = ['ar', 'he', 'fa', 'ur', 'yi', 'ps', 'sd', 'dv'];
  var STORAGE_KEY = 'zivo-ui-language';
  var lang = 'en';
  var bundle = {};
  var fallback = {};
  function dirFor(code) { return RTL.indexOf(String(code || '').toLowerCase()) >= 0 ? 'rtl' : 'ltr'; }
  function has(code) { return LANGUAGES.some(function (l) { return l.code === code; }); }
  function t(key, fallbackText, vars) {
    var s = Object.prototype.hasOwnProperty.call(bundle, key) ? bundle[key]
      : (Object.prototype.hasOwnProperty.call(fallback, key) ? fallback[key] : (fallbackText != null ? fallbackText : key));
    if (vars && typeof vars === 'object') {
      s = String(s).replace(/\{(\w+)\}/g, function (m, k) { return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m; });
    }
    return s;
  }
  function apply(root) {
    var scope = root && root.querySelectorAll ? root : document;
    try {
      scope.querySelectorAll('[data-i18n]').forEach(function (el) {
        var key = el.getAttribute('data-i18n');
        if (!el.hasAttribute('data-i18n-fallback')) el.setAttribute('data-i18n-fallback', el.textContent);
        var fb = el.getAttribute('data-i18n-fallback');
        el.textContent = t(key, fb);
      });
      scope.querySelectorAll('[data-i18n-placeholder]').forEach(function (el) {
        if (!el.hasAttribute('data-i18n-placeholder-orig')) el.setAttribute('data-i18n-placeholder-orig', el.getAttribute('placeholder') || '');
        el.setAttribute('placeholder', t(el.getAttribute('data-i18n-placeholder'), el.getAttribute('data-i18n-placeholder-orig') || ''));
      });
      scope.querySelectorAll('[data-i18n-aria]').forEach(function (el) {
        if (!el.hasAttribute('data-i18n-aria-orig')) el.setAttribute('data-i18n-aria-orig', el.getAttribute('aria-label') || '');
        el.setAttribute('aria-label', t(el.getAttribute('data-i18n-aria'), el.getAttribute('data-i18n-aria-orig') || ''));
      });
      scope.querySelectorAll('[data-i18n-title]').forEach(function (el) {
        if (!el.hasAttribute('data-i18n-title-orig')) el.setAttribute('data-i18n-title-orig', el.getAttribute('title') || '');
        el.setAttribute('title', t(el.getAttribute('data-i18n-title'), el.getAttribute('data-i18n-title-orig') || ''));
      });
    } catch (e) {}
  }
  function loadBundle(code) {
    return fetch('/locales/' + encodeURIComponent(code) + '.json')
      .then(function (r) { return r.ok ? r.json() : {}; })
      .catch(function () { return {}; });
  }
  var seq = 0;
  function setLang(code, opts) {
    opts = opts || {};
    var next = has(code) ? code : 'en';
    lang = next;
    var mySeq = ++seq;
    try { document.documentElement.lang = next; document.documentElement.dir = dirFor(next); } catch (e) {}
    var wantFallback = next !== 'en';
    var needFallback = wantFallback && !Object.keys(fallback).length;
    var bundleJob = loadBundle(next);
    var fallbackJob = needFallback ? loadBundle('en') : Promise.resolve(fallback);
    return Promise.all([bundleJob, fallbackJob]).then(function (pair) {
      if (mySeq !== seq || lang !== next) return next;
      var b = pair[0];
      bundle = (b && typeof b === 'object') ? b : {};
      if (needFallback) fallback = (pair[1] && typeof pair[1] === 'object') ? pair[1] : {};
      else if (!wantFallback) fallback = bundle;
      try { if (next !== 'en') localStorage.setItem(STORAGE_KEY, next); else localStorage.removeItem(STORAGE_KEY); } catch (e) {}
      apply(document);
      try { window.dispatchEvent(new CustomEvent('zivo-i18n-changed', { detail: { lang: next, dir: dirFor(next) } })); } catch (e) {}
      return next;
    });
  }
  function init() {
    var saved = 'en';
    try { saved = localStorage.getItem(STORAGE_KEY) || (window.__zivoPendingLocale || 'en'); } catch (e) {}
    return setLang(saved, { silent: true }).then(function (code) {
      try { window.dispatchEvent(new CustomEvent('zivo-i18n-ready', { detail: { lang: code } })); } catch (e) {}
      return code;
    });
  }
  window.ZivoI18n = {
    version: '1.0.0', languages: LANGUAGES, t: t, apply: apply, setLang: setLang,
    dirFor: dirFor, current: function () { return lang; }, bundle: function () { return bundle; }, init: init
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
