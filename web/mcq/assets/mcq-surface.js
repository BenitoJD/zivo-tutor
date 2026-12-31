/* Shared browser behaviour for the standalone Zivo MCQ surface at /mcq/:
   appearance control, the public sample question and the app account chip. */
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
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#111310' : '#f3f3f3');
    var buttons = document.querySelectorAll('[data-mcq-theme-toggle]');
    var name = 'Appearance: ' + label(pref);
    Array.prototype.forEach.call(buttons, function (btn) {
      btn.setAttribute('aria-label', name);
      btn.title = name;
      var text = btn.querySelector('[data-mcq-theme-label]');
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
    Array.prototype.forEach.call(document.querySelectorAll('[data-mcq-theme-toggle]'), function (btn) {
      btn.addEventListener('click', cycleTheme);
    });
    if (media && typeof media.addEventListener === 'function') {
      media.addEventListener('change', function () { if (readPref() === 'auto') syncTheme('auto'); });
    }
  }

  /* Public sample question on the landing page. */
  function initDemo() {
    var demos = document.querySelectorAll('[data-mcq-demo]');
    Array.prototype.forEach.call(demos, function (demo) {
      var options = Array.prototype.slice.call(demo.querySelectorAll('.m-demo-opt'));
      if (!options.length) return;
      var fb = demo.querySelector('.m-demo-fb');
      var verdictEl = demo.querySelector('[data-fb-verdict]');
      var coreEl = demo.querySelector('[data-fb-core]');
      var noteEl = demo.querySelector('[data-fb-note]');
      var takeEl = demo.querySelector('[data-fb-takeaway]');
      var citationEl = demo.querySelector('[data-fb-citation]');
      var sourceEl = demo.querySelector('[data-fb-source]');
      var explainerEl = demo.querySelector('[data-fb-explainer]');
      var resetBtn = demo.querySelector('[data-demo-reset]');
      var correctIdx = Number(demo.getAttribute('data-correct'));
      if (!(correctIdx >= 0 && correctIdx < options.length)) correctIdx = 0;

      function reset() {
        delete demo.dataset.answered;
        options.forEach(function (btn) {
          btn.disabled = false;
          btn.classList.remove('is-correct', 'is-wrong', 'is-muted');
          var mark = btn.querySelector('.m-demo-mark');
          if (mark) mark.textContent = '';
        });
        if (fb) {
          fb.hidden = true;
          fb.classList.remove('is-correct', 'is-wrong');
        }
      }
      function choose(btn) {
        if (demo.dataset.answered) return;
        var idx = Number(btn.getAttribute('data-index'));
        var correct = idx === correctIdx;
        var letter = demo.getAttribute('data-answer-letter') || String.fromCharCode(65 + correctIdx);
        demo.dataset.answered = '1';
        options.forEach(function (opt, i) {
          opt.disabled = true;
          opt.classList.remove('is-muted');
          var mark = opt.querySelector('.m-demo-mark');
          if (i === correctIdx) {
            opt.classList.add('is-correct');
            if (mark) mark.textContent = '✓ Correct';
          } else if (i === idx) {
            opt.classList.add('is-wrong');
            if (mark) mark.textContent = '✗ Your answer';
          } else {
            opt.classList.add('is-muted');
            if (mark) mark.textContent = '';
          }
        });
        if (verdictEl) verdictEl.textContent = correct ? '✓ Correct' : ('✗ Not quite. The correct answer is ' + letter + '.');
        if (coreEl) coreEl.textContent = demo.getAttribute('data-core') || '';
        if (noteEl) noteEl.textContent = btn.getAttribute('data-note') || '';
        if (takeEl) takeEl.textContent = demo.getAttribute('data-takeaway') || '';
        if (citationEl) citationEl.textContent = demo.getAttribute('data-citation') || '';
        if (sourceEl) {
          var sourceUrl = demo.getAttribute('data-source-url') || '';
          if (sourceUrl) {
            sourceEl.href = sourceUrl;
            sourceEl.hidden = false;
          } else {
            sourceEl.hidden = true;
          }
        }
        if (explainerEl) {
          var url = demo.getAttribute('data-explainer') || '';
          if (url) explainerEl.setAttribute('href', url); else explainerEl.hidden = true;
        }
        if (fb) {
          fb.hidden = false;
          fb.classList.toggle('is-correct', correct);
          fb.classList.toggle('is-wrong', !correct);
          try { fb.scrollIntoView({ block: 'nearest' }); } catch (e) {}
        }
      }
      options.forEach(function (btn) { btn.addEventListener('click', function () { choose(btn); }); });
      if (resetBtn) resetBtn.addEventListener('click', function () {
        reset();
        if (options[0]) { try { options[0].focus({ preventScroll: true }); } catch (e) {} }
      });
    });
  }

  window.ZivoMcqDemo = {
    state: function () {
      var demo = document.querySelector('[data-mcq-demo]');
      if (!demo) return null;
      var fb = demo.querySelector('.m-demo-fb');
      return {
        answered: demo.dataset.answered === '1',
        feedbackVisible: !!(fb && !fb.hidden),
        verdict: (demo.querySelector('[data-fb-verdict]') || {}).textContent || '',
        correct: fb ? fb.classList.contains('is-correct') : false,
        options: Array.prototype.map.call(demo.querySelectorAll('.m-demo-opt'), function (b) {
          return { idx: Number(b.getAttribute('data-index')), disabled: b.disabled,
            cls: b.className, mark: (b.querySelector('.m-demo-mark') || {}).textContent || '' };
        })
      };
    }
  };

  /* Account chip in the standalone app header. Local no-auth mode hides it. */
  function initAccount() {
    var slot = document.querySelector('[data-mcq-account]');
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
        avatar.className = 'mcq-avatar' + (user ? '' : ' is-guest');
        avatar.setAttribute('aria-hidden', 'true');
        avatar.textContent = initial;
        slot.appendChild(avatar);
        if (user) {
          if (name) {
            var nm = document.createElement('span');
            nm.className = 'mcq-account-name';
            nm.textContent = name;
            slot.appendChild(nm);
          }
          var rule = document.createElement('span');
          rule.className = 'mcq-account-rule';
          rule.setAttribute('aria-hidden', 'true');
          slot.appendChild(rule);
          var out = document.createElement('a');
          out.className = 'mcq-account-link';
          out.href = '/api/auth/logout';
          out.textContent = 'Sign out';
          slot.appendChild(out);
        } else {
          var nm2 = document.createElement('span');
          nm2.className = 'mcq-account-name';
          nm2.textContent = 'Guest';
          slot.appendChild(nm2);
          var rule2 = document.createElement('span');
          rule2.className = 'mcq-account-rule';
          rule2.setAttribute('aria-hidden', 'true');
          slot.appendChild(rule2);
          var signIn = document.createElement('a');
          signIn.className = 'mcq-account-link';
          signIn.href = '/login?next=%2Fmcq%2F';
          signIn.textContent = 'Sign in';
          slot.appendChild(signIn);
        }
      })
      .catch(function () { slot.hidden = true; });
  }

  function initRefresh() {
    var btn = document.getElementById('mcqRefreshBtn');
    if (!btn) return;
    btn.addEventListener('click', function () {
      if (window.ZivoPrep && typeof window.ZivoPrep.load === 'function') {
        window.ZivoPrep.load(true);
      }
    });
  }

  /* Mobile menu toggles for the landing and the app header. */
  function initMenu() {
    var buttons = document.querySelectorAll('[data-mcq-menu-toggle]');
    Array.prototype.forEach.call(buttons, function (btn) {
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

  function initBreakdown() {
    var buttons = document.querySelectorAll('[data-mcq-breakdown-toggle]');
    if (!buttons.length) return;
    var panel = document.getElementById('mcqBreakdown');
    if (!panel) return;
    function setOpen(open) {
      panel.hidden = !open;
      Array.prototype.forEach.call(buttons, function (btn) {
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        var more = btn.querySelector('.m-stat-more');
        if (more) {
          var label = open ? 'Hide breakdown ' : 'See breakdown ';
          more.innerHTML = label + '<i aria-hidden="true">' + (open ? '' : '+') + '</i>';
        }
      });
    }
    Array.prototype.forEach.call(buttons, function (btn) {
      btn.addEventListener('click', function () {
        setOpen(panel.hidden);
        if (!panel.hidden) {
          try { panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (e) {}
        }
      });
    });
    Array.prototype.forEach.call(document.querySelectorAll('[data-mcq-breakdown-close]'), function (btn) {
      btn.addEventListener('click', function () {
        setOpen(false);
        if (buttons[0]) { try { buttons[0].focus({ preventScroll: true }); } catch (e) {} }
      });
    });
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && !panel.hidden) {
        setOpen(false);
        if (buttons[0]) { try { buttons[0].focus({ preventScroll: true }); } catch (e) {} }
      }
    });
  }

  function boot() {
    initTheme();
    initDemo();
    initAccount();
    initRefresh();
    initMenu();
    initBreakdown();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
