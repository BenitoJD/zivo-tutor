/* Zivo Learning Chat v2 - accessibility and inclusion module (contract section F).
   Owns:
   - prefs-driven body classes and the slim Accessibility bar above the composer
   - Straight Talk plain-language reply rewrite with Show original
   - Two-Lane Answers (English + home language, paragraph aligned, glossary, fallback)
   - Focus Lane micro-task card (Done / Back / Next, reading time, stuck, park, 60s break, parked tray)
   - Sound It Out word popover with syllables, speech and tricky words tray
   - Thread Torch screen-reader toolbar, landmarks, polite live region, shortcuts
   - Heard That Right? voice confirmation card and fixed visual state strip
   - Math Out Loud: speak equation, step explore, copy as simple Nemeth map
   - Fair Check quiz tools: read aloud, option replay, narrow to two, voice answer, retry, untimed
   - Switch Path scanning with Space/Enter select and Back/Next
   - Open Door: Kids' Garden (PIN locked exit, grown-up handoff) and Call Mode
   Every feature guards window.ZivoLearning and existing globals, and degrades
   silently when a global or endpoint is missing. ASCII only. No HTML strings. */
(function () {
  'use strict';
  if (window.__zivoLearningAccessInstalled) return;
  window.__zivoLearningAccessInstalled = true;

  var VERSION = '1.0.0';
  var PIN_KEY = 'zivo-kids-pin-hash';
  var HEARD_KEY = 'zivo-heard-confirm';
  var ACCEPT_LANG_KEY = 'zivo-two-lane-lang';

  /* ------------------------------------------------------------------ *
   * 0. Tiny helpers
   * ------------------------------------------------------------------ */
  function ZL() {
    try { return (window.ZivoLearning && typeof window.ZivoLearning === 'object') ? window.ZivoLearning : null; } catch (e) { return null; }
  }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function setAttrs(node, attrs) {
    if (!node || !attrs) return node;
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === undefined || v === null || v === false) return;
      if (k === 'pressed') node.setAttribute('aria-pressed', v ? 'true' : 'false');
      else if (k === 'expanded') node.setAttribute('aria-expanded', v ? 'true' : 'false');
      else if (k === 'disabled') node.disabled = !!v;
      else if (k === 'hidden') node.hidden = !!v;
      else node.setAttribute(k, v === true ? 'true' : String(v));
    });
    return node;
  }
  function btn(label, cls, onClick, attrs) {
    var b = el('button', cls || 'zl-acc-btn', label);
    b.type = 'button';
    if (onClick) b.addEventListener('click', onClick);
    setAttrs(b, attrs);
    return b;
  }
  function uid(prefix) {
    return String(prefix || 'zl') + '-' + Math.random().toString(36).slice(2, 9);
  }
  function clamp(n, lo, hi) { return Math.max(lo, Math.min(hi, n)); }
  function collapse(s) {
    return String(s == null ? '' : s).replace(/\u00a0/g, ' ').replace(/[ \t\r\n]+/g, ' ').trim();
  }
  var memStore = {};
  function lsGet(k) {
    try { return window.localStorage.getItem(k); } catch (e) { return Object.prototype.hasOwnProperty.call(memStore, k) ? memStore[k] : null; }
  }
  function lsSet(k, v) {
    try { window.localStorage.setItem(k, String(v)); } catch (e) { memStore[k] = String(v); }
  }
  function lsRemove(k) {
    try { window.localStorage.removeItem(k); } catch (e) { delete memStore[k]; }
  }
  function zlToast(msg) {
    var text = String(msg == null ? '' : msg);
    if (!text) return;
    var z = ZL();
    try { if (z && typeof z.toast === 'function') { z.toast(text); return; } } catch (e) {}
    try { if (typeof window.toast === 'function') { window.toast(text); return; } } catch (e) {}
    try { if (typeof window.showToast === 'function') { window.showToast(text); return; } } catch (e) {}
  }
  function getSid() {
    var z = ZL();
    try { if (z && typeof z.sid === 'function') { var s = z.sid(); if (s) return String(s); } } catch (e) {}
    try { if (typeof sessionId === 'string' && sessionId) return sessionId; } catch (e) {}
    return '';
  }
  function zlApi(action, payload) {
    var body = {};
    if (payload && typeof payload === 'object') {
      Object.keys(payload).forEach(function (k) { body[k] = payload[k]; });
    }
    try {
      var z = ZL();
      if (z && typeof z.api === 'function') {
        var p = z.api(action, body);
        if (p && typeof p.then === 'function') return p.then(function (r) { return (r && typeof r === 'object') ? r : {}; }, function () { return {}; });
        return Promise.resolve((p && typeof p === 'object') ? p : {});
      }
    } catch (e) {}
    try {
      if (typeof fetch !== 'function') return Promise.resolve({});
      body.action = action;
      var sid = getSid();
      if (sid && body.session_id === undefined) body.session_id = sid;
      return fetch('/api/learning/action', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(body)
      }).then(function (r) { return r.json().catch(function () { return {}; }); })
        .then(function (d) { return (d && typeof d === 'object') ? d : {}; })
        .catch(function () { return {}; });
    } catch (e) { return Promise.resolve({}); }
  }
  function plainOf(text) {
    var raw = String(text == null ? '' : text);
    var z = ZL();
    try {
      if (z && typeof z.plain === 'function') {
        var p = z.plain(raw);
        if (typeof p === 'string' && p.trim()) return p;
      }
    } catch (e) {}
    return raw.replace(/[*_`>#]+/g, ' ').replace(/\[(.*?)\]\((.*?)\)/g, '$1').trim();
  }
  function nodePlain(node) {
    if (!node) return '';
    var t = '';
    try { t = node.innerText; } catch (e) {}
    if (!t) t = node.textContent || '';
    return String(t).replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
  }
  function rowRawText(row) {
    if (!row) return '';
    if (typeof row._replyText === 'string' && row._replyText.trim()) return row._replyText;
    var tx = row.querySelector('.ai-text');
    return tx ? nodePlain(tx) : '';
  }
  function rowVisibleText(row) {
    if (!row) return '';
    var tx = row.querySelector('.ai-text');
    if (!tx) return plainOf(rowRawText(row));
    return nodePlain(tx) || plainOf(rowRawText(row));
  }
  function rowSpeakText(row) {
    return collapse(rowVisibleText(row));
  }
  function rowMessageId(row) {
    if (!row) return undefined;
    var mid = row.dataset && row.dataset.messageId;
    if (mid === undefined || mid === null || mid === '') return undefined;
    return mid;
  }
  function rowLesson(row, opts) {
    var lesson = null;
    var z = ZL();
    try { if (z && typeof z.lessonForRow === 'function') lesson = z.lessonForRow(row); } catch (e) {}
    if (!lesson && opts) {
      try { if (z && typeof z.lessonFor === 'function') lesson = z.lessonFor(opts); } catch (e) {}
      if (!lesson && opts.lesson) lesson = opts.lesson;
    }
    if (!lesson && row && row._lesson) lesson = row._lesson;
    if (!lesson && row && row.dataset && row.dataset.messageId) {
      try { if (z && z.state && z.state.lessons) lesson = z.state.lessons[String(row.dataset.messageId)] || null; } catch (e) {}
    }
    return (lesson && typeof lesson === 'object') ? lesson : null;
  }
  var readTimers = (typeof WeakMap === 'function') ? new WeakMap() : null;
  function setReadBtn(b, on, labelRead, labelStop) {
    if (!b) return;
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    var lbl = b.querySelector ? b.querySelector('.zl-read-label') : null;
    if (lbl) lbl.textContent = on ? labelStop : labelRead;
    else b.textContent = on ? labelStop : labelRead;
  }
  function toggleReadButton(b, text, opts, labelRead, labelStop) {
    if (!b) return;
    var on = b.getAttribute('aria-pressed') === 'true';
    if (on) {
      stopSpeak();
      setReadBtn(b, false, labelRead, labelStop);
      if (readTimers) { var p = readTimers.get(b); if (p) { clearTimeout(p); readTimers.delete(b); } }
      return;
    }
    var ok = doSpeak(text, opts || {});
    if (!ok) { zlToast('Read aloud is not available right now.'); return; }
    setReadBtn(b, true, labelRead, labelStop);
    if (readTimers) {
      var prev = readTimers.get(b); if (prev) clearTimeout(prev);
      var words = String(text || '').split(/\s+/).filter(Boolean).length;
      var ms = clamp(words / 2.4 * 1000 + 1500, 2000, 180000);
      readTimers.set(b, setTimeout(function () {
        if (b.getAttribute('aria-pressed') === 'true' && b.isConnected) setReadBtn(b, false, labelRead, labelStop);
        readTimers.delete(b);
      }, ms));
    }
  }
  function doSpeak(text, opts) {
    var t = collapse(String(text == null ? '' : text));
    if (!t) return false;
    opts = opts || {};
    var z = ZL();
    try {
      if (z && typeof z.speak === 'function') {
        var o = {};
        if (opts.speed !== undefined) o.speed = opts.speed;
        if (opts.lang) o.lang = opts.lang;
        if (opts.voice) o.voice = opts.voice;
        z.speak(t, o);
        return true;
      }
    } catch (e) {}
    try {
      if (window.speechSynthesis && window.SpeechSynthesisUtterance) {
        window.speechSynthesis.cancel();
        var u = new window.SpeechSynthesisUtterance(t);
        if (opts.speed !== undefined) { var sp = Number(opts.speed); if (sp >= 0.5 && sp <= 1.6) u.rate = sp; }
        if (opts.lang) u.lang = String(opts.lang);
        window.speechSynthesis.speak(u);
        return true;
      }
    } catch (e) {}
    return false;
  }
  function stopSpeak() {
    var z = ZL();
    try { if (z && typeof z.stopSpeak === 'function') z.stopSpeak(); } catch (e) {}
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
  }
  function cancelCallAudio() {
    stopSpeak();
    try { if (window.ZivoVoice && typeof window.ZivoVoice.stop === 'function') window.ZivoVoice.stop(); } catch (e) {}
    try { if (typeof window.stopAck === 'function') window.stopAck(); } catch (e) {}
    try { if (window.ZivoListen && typeof window.ZivoListen.pause === 'function') window.ZivoListen.pause(); } catch (e) {}
    try { if (typeof window.stopSpokenPlayback === 'function') window.stopSpokenPlayback(); } catch (e) {}
    try {
      var a = getAudioEl();
      if (a && !a.paused) a.pause();
    } catch (e) {}
  }
  function askZivo(text) {
    var t = String(text == null ? '' : text).trim();
    if (!t) return;
    var z = ZL();
    try { if (z && typeof z.ask === 'function') { z.ask(t); return; } } catch (e) {}
    try { if (typeof window.askFollowUp === 'function') { window.askFollowUp(t); return; } } catch (e) {}
    try {
      var input = document.getElementById('input');
      var send = document.getElementById('sendBtn');
      if (input) {
        input.value = t;
        try { input.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
        if (send && !send.disabled) send.click();
      }
    } catch (e) {}
  }
  function copyText(text) {
    text = String(text == null ? '' : text);
    return new Promise(function (resolve) {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () { resolve(true); }, function () { resolve(fallbackCopy(text)); });
          return;
        }
      } catch (e) {}
      resolve(fallbackCopy(text));
    });
  }
  function fallbackCopy(text) {
    try {
      var ta = el('textarea');
      ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.left = '-9999px'; ta.style.top = '0';
      document.body.appendChild(ta); ta.focus(); ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) {}
      ta.remove();
      return !!ok;
    } catch (e) { return false; }
  }
  function reduceMotion() {
    try { return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches); } catch (e) { return false; }
  }
  function getAudioEl() {
    try { if (typeof audioEl !== 'undefined' && audioEl) return audioEl; } catch (e) {}
    try { return window.audioEl || null; } catch (e) {}
    return null;
  }
  function callGlobal(name, args) {
    try {
      var fn = window[name];
      if (typeof fn === 'function') return fn.apply(window, args || []);
    } catch (e) {}
    return undefined;
  }
  function bodyHas(cls) {
    try { return !!(document.body && document.body.classList.contains(cls)); } catch (e) { return false; }
  }
  function voiceState() {
    try { return (document.body && document.body.dataset && document.body.dataset.state) || 'idle'; } catch (e) { return 'idle'; }
  }
  function injectCss() {
    try {
      if (document.getElementById('zl-access-css')) return;
      if (document.querySelector('link[rel="stylesheet"][href*="learning_access.css"]')) return;
      var l = document.createElement('link');
      l.id = 'zl-access-css'; l.rel = 'stylesheet'; l.href = '/features/learning_access.css';
      (document.head || document.documentElement).appendChild(l);
    } catch (e) {}
  }

  /* ---------- Modal (ZL.openModal when present, own fallback otherwise) ---------- */
  var fallbackModal = null;
  function openDialog(opts) {
    opts = opts || {};
    var z = ZL();
    if (z && typeof z.openModal === 'function') {
      try {
        var m = z.openModal(opts);
        if (m && m.body && m.card) {
          return {
            overlay: m.overlay, card: m.card, body: m.body, native: true,
            close: function () {
              try { if (typeof m.close === 'function') m.close(); else if (typeof z.closeModal === 'function') z.closeModal(); } catch (e) {}
            }
          };
        }
      } catch (e) {}
    }
    return openFallbackModal(opts);
  }
  function openFallbackModal(opts) {
    opts = opts || {};
    if (fallbackModal) { try { fallbackModal.close(); } catch (e) {} }
    var prevFocus = document.activeElement;
    var overlay = el('div', 'zl-acc-overlay');
    overlay.setAttribute('role', 'presentation');
    var card = el('div', 'zl-acc-card' + (opts.wide ? ' is-wide' : ''));
    card.setAttribute('role', 'dialog'); card.setAttribute('aria-modal', 'true'); card.tabIndex = -1;
    var titleId = uid('zl-acc-title');
    card.setAttribute('aria-labelledby', titleId);
    var head = el('div', 'zl-acc-card-head');
    var titles = el('div', 'zl-acc-titles');
    if (opts.kicker) titles.appendChild(el('div', 'zl-acc-kicker', opts.kicker));
    var h = el('h2', 'zl-acc-title', opts.title || 'Zivo');
    h.id = titleId; titles.appendChild(h);
    head.appendChild(titles);
    var closeBtn = btn('Close', 'zl-acc-btn zl-acc-close', function () { close(); }, { 'aria-label': 'Close dialog' });
    head.appendChild(closeBtn);
    var body = el('div', 'zl-acc-body');
    card.append(head, body);
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    var closed = false;
    function close() {
      if (closed) return; closed = true;
      document.removeEventListener('keydown', onKey, true);
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
      if (fallbackModal && fallbackModal.overlay === overlay) fallbackModal = null;
      try { if (typeof opts.onClose === 'function') opts.onClose(); } catch (e) {}
      try { if (prevFocus && prevFocus.focus && document.contains(prevFocus)) prevFocus.focus({ preventScroll: true }); } catch (e) {}
    }
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key === 'Tab') {
        var f = Array.prototype.slice.call(card.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter(function (n) { return n.getClientRects().length > 0 && !n.hidden; });
        if (!f.length) return;
        var first = f[0], last = f[f.length - 1];
        if (e.shiftKey && (document.activeElement === first || document.activeElement === card)) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    }
    overlay.addEventListener('mousedown', function (e) { if (e.target === overlay) close(); });
    document.addEventListener('keydown', onKey, true);
    fallbackModal = { overlay: overlay, card: card, body: body, close: close, native: false };
    try { card.focus({ preventScroll: true }); } catch (e) {}
    return fallbackModal;
  }
  function modalIsOpen() {
    if (fallbackModal && fallbackModal.overlay && fallbackModal.overlay.parentNode) return true;
    try {
      var mods = document.querySelectorAll('.zl-modal, [role="dialog"][aria-modal="true"]');
      for (var i = 0; i < mods.length; i++) {
        var m = mods[i];
        if (m.id === 'zl-torch-live') continue;
        if (m.classList && (m.classList.contains('zl-sound-pop') || m.classList.contains('zl-acc-card') || m.classList.contains('zl-call-panel'))) continue;
        if (m.getClientRects().length > 0) return true;
      }
    } catch (e) {}
    return false;
  }

  /* ------------------------------------------------------------------ *
   * 1. State, prefs, body classes
   * ------------------------------------------------------------------ */
  var prefs = {};
  var prefsKnown = false;
  var lastState = null;
  var serverParked = [];
  var localParked = [];
  var localTricky = [];

  function normalizePrefs(raw) {
    raw = (raw && typeof raw === 'object') ? raw : {};
    return {
      straight_talk: !!raw.straight_talk,
      focus_lane: !!raw.focus_lane,
      thread_torch: !!raw.thread_torch,
      fair_check: !!raw.fair_check,
      switch_path: !!raw.switch_path,
      kids_mode: !!raw.kids_mode,
      call_mode: !!raw.call_mode,
      whisper_mode: !!raw.whisper_mode,
      heard_confirm: !!raw.heard_confirm,
      two_lane_lang: typeof raw.two_lane_lang === 'string' ? raw.two_lane_lang.trim() : '',
      tts_lang: (typeof raw.tts_lang === 'string' && raw.tts_lang.trim()) ? raw.tts_lang.trim() : 'en-us',
      code_switch_lang: typeof raw.code_switch_lang === 'string' ? raw.code_switch_lang : ''
    };
  }
  function heardConfirmEnabled() {
    if (prefsKnown) return prefs.heard_confirm === true;
    return lsGet(HEARD_KEY) === '1';
  }
  function handleState(st) {
    if (!st || typeof st !== 'object') return;
    lastState = st;
    if (st.prefs && typeof st.prefs === 'object') {
      prefs = normalizePrefs(st.prefs);
      prefsKnown = true;
    }
    if (Array.isArray(st.tricky_words)) {
      localTricky = st.tricky_words.map(function (w) { return collapse(String(w || '')).toLowerCase(); }).filter(Boolean);
    }
    if (Array.isArray(st.parked)) syncParkedFromState(st.parked);
    applyAll();
  }
  function setPref(key, value) {
    prefs[key] = value;
    prefsKnown = true;
    applyAll();
    var patch = {}; patch[key] = value;
    zlApi('prefs_set', { prefs: patch }).then(function (res) {
      if (res && res.prefs && typeof res.prefs === 'object') {
        prefs = normalizePrefs(res.prefs); prefsKnown = true; applyAll();
      }
    });
  }
  var BODY_PREF_CLASSES = [
    ['straight_talk', ['mode-straight', 'zl-mode-straight']],
    ['focus_lane', ['mode-focus-lane', 'zl-mode-focus-lane']],
    ['thread_torch', ['mode-thread-torch', 'zl-mode-thread-torch']],
    ['fair_check', ['mode-fair-check', 'zl-mode-fair-check']],
    ['switch_path', ['mode-switch-path', 'zl-mode-switch-path']],
    ['kids_mode', ['mode-kids', 'zl-kids']],
    ['call_mode', ['mode-call', 'zl-call']],
    ['whisper_mode', ['mode-whisper', 'zl-mode-whisper']]
  ];
  function applyBodyClasses() {
    var b = document.body; if (!b) return;
    BODY_PREF_CLASSES.forEach(function (row) {
      var on = !!prefs[row[0]];
      row[1].forEach(function (c) { b.classList.toggle(c, on); });
    });
  }
  function applyAll() {
    applyBodyClasses();
    ensureAccessBar(); updateAccessCounts();
    updateTwoLaneLabels();
    syncFocusCards();
    defineSyncTorchSafe();
    syncSwitchPathPref();
    syncKidsMode();
    syncCallMode();
    updateStateStrip();
    updateFairPrefs();
    updateParkedCounts();
    refreshTrickyTray();
    refreshParkedTray();
    updateCallLive();
    scheduleScan();
  }
  function defineSyncTorchSafe() { if (typeof syncTorch === 'function') syncTorch(); }

  /* ------------------------------------------------------------------ *
   * 2. Parked tray + tricky words shared helpers
   * ------------------------------------------------------------------ */
  function syncParkedFromState(list) {
    serverParked = (Array.isArray(list) ? list : []).filter(function (it) { return it && typeof it === 'object'; }).map(function (it) {
      return { id: it.id != null ? it.id : '', question: collapse(String(it.question || it.text || '')), why: collapse(String(it.why || it.reason || '')) };
    }).filter(function (it) { return it.question; });
    localParked = localParked.filter(function (lp) {
      return !serverParked.some(function (sp) { return ((sp.id && lp.id && String(sp.id) === String(lp.id)) || collapse(sp.question) === collapse(lp.question)); });
    });
  }
  function allParked() {
    return serverParked.concat(localParked);
  }
  function parkedCount() { return allParked().length; }
  function parkQuestion(question, why) {
    var q = collapse(String(question || ''));
    var w = collapse(String(why || ''));
    if (!q) q = 'A step from this reply';
    var localEntry = { id: '', question: q, why: w, local: true };
    localParked.unshift(localEntry);
    updateParkedCounts();
    zlApi('park_add', { question: q, why: w }).then(function (res) {
      if (res && res.state && Array.isArray(res.state.parked)) {
        syncParkedFromState(res.state.parked);
        updateParkedCounts(); refreshParkedTray();
      } else if (res && Array.isArray(res.parked)) {
        syncParkedFromState(res.parked);
        updateParkedCounts(); refreshParkedTray();
      } else if (res && res.ok) {
        try { var z = ZL(); if (z && typeof z.refreshState === 'function') z.refreshState(); } catch (e) {}
      }
    });
    return true;
  }
  function updateParkedCounts() {
    var n = parkedCount();
    Array.prototype.forEach.call(document.querySelectorAll('.zl-focus-parked-btn, [data-zl-parked-count]'), function (b) {
      b.textContent = 'Parked (' + n + ')';
      if (b.id !== 'zl-access-parked') b.setAttribute('aria-label', 'Open parked tray, ' + n + ' parked item' + (n === 1 ? '' : 's'));
    });
    var bar = document.getElementById('zl-access-parked');
    if (bar) {
      bar.textContent = 'Parked (' + n + ')';
      bar.setAttribute('aria-label', 'Open parked tray, ' + n + ' parked item' + (n === 1 ? '' : 's'));
    }
  }
  function trickySaved(word) {
    var w = collapse(String(word || '')).toLowerCase();
    return localTricky.indexOf(w) >= 0;
  }
  function saveTrickyWord(word) {
    var w = collapse(String(word || '')).toLowerCase();
    if (!w) return Promise.resolve(false);
    var already = trickySaved(w);
    if (!already) { localTricky.push(w); updateAccessCounts(); refreshTrickyTray(); }
    return zlApi('tricky_add', { word: w }).then(function (res) {
      if (res && Array.isArray(res.tricky_words)) {
        localTricky = res.tricky_words.map(function (x) { return collapse(String(x || '')).toLowerCase(); }).filter(Boolean);
        updateAccessCounts(); refreshTrickyTray();
      }
      return !!(res && res.ok) || already;
    });
  }
  function updateAccessCounts() {
    var t = document.getElementById('zl-access-tricky');
    if (t) {
      t.textContent = 'Tricky words (' + localTricky.length + ')';
      t.setAttribute('aria-label', 'Open tricky words tray, ' + localTricky.length + ' saved word' + (localTricky.length === 1 ? '' : 's'));
    }
    var p = document.getElementById('zl-access-parked');
    if (p) {
      var n = parkedCount();
      p.textContent = 'Parked (' + n + ')';
      p.setAttribute('aria-label', 'Open parked tray, ' + n + ' parked item' + (n === 1 ? '' : 's'));
    }
    var s = document.getElementById('zl-access-scan');
    if (s) s.setAttribute('aria-pressed', prefs.switch_path ? 'true' : 'false');
  }

  /* ------------------------------------------------------------------ *
   * 3. Slim Accessibility bar above the composer (tricky, parked, Switch Path)
   * ------------------------------------------------------------------ */
  function ensureAccessBar() {
    if (document.getElementById('zl-access-bar')) return;
    var wrap = document.querySelector('.composer-wrap');
    if (!wrap) return;
    var bar = el('div', 'zl-access-bar');
    bar.id = 'zl-access-bar';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Accessibility tools');
    bar.appendChild(el('span', 'zl-access-label', 'Access'));
    var tricky = btn('Tricky words (0)', 'zl-acc-btn zl-access-btn', openTrickyTray, { id: 'zl-access-tricky', 'aria-label': 'Open tricky words tray' });
    var parked = btn('Parked (0)', 'zl-acc-btn zl-access-btn', openParkedTray, { id: 'zl-access-parked', 'aria-label': 'Open parked tray' });
    var scan = btn('Switch Path', 'zl-acc-btn zl-access-btn', function () {
      setPref('switch_path', !prefs.switch_path);
    }, { id: 'zl-access-scan', 'aria-label': 'Toggle Switch Path scanning', pressed: !!prefs.switch_path });
    bar.append(tricky, parked, scan);
    wrap.insertBefore(bar, wrap.firstChild);
  }

  /* ------------------------------------------------------------------ *
   * 4. Thread observation + per-reply mounting
   * ------------------------------------------------------------------ */
  var scanTimer = 0;
  var threadObserver = null;
  function scheduleScan() {
    if (scanTimer) return;
    scanTimer = setTimeout(function () { scanTimer = 0; try { scanThread(); } catch (e) {} }, 90);
  }
  function isBusyRow(row) {
    return !!(row && (row.classList.contains('is-working') || row.classList.contains('streaming-answer') || row.dataset.streaming === 'true'));
  }
  function mountReply(row, opts) {
    if (!row || !row.classList || !row.classList.contains('ai')) return;
    row.dataset.zlAccessMounted = '1';
    ensureReplyButtons(row);
    if (prefs.focus_lane) mountFocusCardIfNeeded(row);
    enhanceMath(row);
    enhanceRowQuizzes(row);
    applyTorchRow(row);
  }
  function scanThread() {
    var thread = document.getElementById('thread');
    if (!thread) return;
    var rows = thread.querySelectorAll('.msg.ai');
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      if (row.classList.contains('is-working')) { if (torchOn) markStreamingRow(row); continue; }
      if (isBusyRow(row)) { if (torchOn) markStreamingRow(row); continue; }
      if (row.dataset.zlAccessMounted !== '1') mountReply(row, {});
      else {
        ensureReplyButtons(row);
        if (prefs.focus_lane) mountFocusCardIfNeeded(row);
        enhanceMath(row);
        enhanceRowQuizzes(row);
        applyTorchRow(row);
      }
      if (torchOn) scheduleTorchAnnounce(row);
    }
    if (prefs.focus_lane) syncFocusCards();
    var quizzes = thread.querySelectorAll('.quiz');
    for (var q = 0; q < quizzes.length; q++) {
      if (quizzes[q].dataset.zlFairDone !== '1') { try { enhanceQuizCard(quizzes[q], null); } catch (e) {} }
    }
    updateCallLive();
    if (scan.on) rebuildScanItems();
  }
  function installThreadObserver() {
    var thread = document.getElementById('thread');
    if (!thread || !window.MutationObserver) return;
    if (threadObserver) threadObserver.disconnect();
    threadObserver = new MutationObserver(function () { scheduleScan(); });
    try {
      threadObserver.observe(thread, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden', 'data-answered'] });
    } catch (e) {}
    scheduleScan();
  }

  /* ------------------------------------------------------------------ *
   * 5. Straight Talk + Two-Lane Answers
   * ------------------------------------------------------------------ */
  var LANGS = {
    hi: 'Hindi', bn: 'Bengali', ta: 'Tamil', te: 'Telugu', mr: 'Marathi', gu: 'Gujarati', kn: 'Kannada',
    ml: 'Malayalam', pa: 'Punjabi', or: 'Odia', as: 'Assamese', ur: 'Urdu', ne: 'Nepali', si: 'Sinhala',
    es: 'Spanish', fr: 'French', de: 'German', it: 'Italian', pt: 'Portuguese', nl: 'Dutch', ru: 'Russian',
    pl: 'Polish', tr: 'Turkish', ar: 'Arabic', he: 'Hebrew', fa: 'Persian', sw: 'Swahili', ha: 'Hausa',
    yo: 'Yoruba', ig: 'Igbo', am: 'Amharic', so: 'Somali', zh: 'Chinese', ja: 'Japanese', ko: 'Korean',
    vi: 'Vietnamese', th: 'Thai', id: 'Indonesian', ms: 'Malay', tl: 'Filipino', uk: 'Ukrainian', ro: 'Romanian',
    el: 'Greek', cs: 'Czech', sv: 'Swedish', no: 'Norwegian', da: 'Danish', fi: 'Finnish', hu: 'Hungarian'
  };
  function langLabel(code) {
    var raw = collapse(String(code || ''));
    if (!raw) return LANGS.hi;
    var key = raw.toLowerCase();
    if (LANGS[key]) return LANGS[key];
    return raw.length <= 14 ? raw.charAt(0).toUpperCase() + raw.slice(1) : raw.slice(0, 14);
  }
  function langSpeak(code) {
    var c = collapse(String(code || '')).toLowerCase();
    var map = { hi: 'hi-IN', bn: 'bn-IN', ta: 'ta-IN', te: 'te-IN', mr: 'mr-IN', gu: 'gu-IN', kn: 'kn-IN', ml: 'ml-IN', pa: 'pa-IN', ur: 'ur-PK', es: 'es-ES', fr: 'fr-FR', de: 'de-DE', ar: 'ar-SA', zh: 'zh-CN', ja: 'ja-JP', ko: 'ko-KR', pt: 'pt-BR', ru: 'ru-RU', id: 'id-ID', tr: 'tr-TR', sw: 'sw-KE' };
    if (map[c]) return map[c];
    if (c && c.length <= 3) return c;
    return 'en-US';
  }
  function effectiveTwoLaneLang() { return prefs.two_lane_lang || 'hi'; }
  function updateTwoLaneLabels() {
    var lang = effectiveTwoLaneLang();
    Array.prototype.forEach.call(document.querySelectorAll('[data-zl-act="two-lane"]'), function (b) {
      b.textContent = 'English + ' + langLabel(lang);
      b.setAttribute('aria-label', 'Two-lane answer: show this reply in English and ' + langLabel(lang) + ' side by side');
    });
  }
  function ensureReplyButtons(row) {
    if (!row) return;
    var existing = row.querySelector('.zl-reply-tools .zl-reply-btn, .reply-actions .zl-reply-btn');
    if (existing) return;
    var body = row.querySelector('.ai-body'); if (!body) return;
    var acts = row.querySelector('.reply-actions');
    var host = acts || el('div', 'zl-reply-tools');
    if (!acts) body.appendChild(host);
    var st = btn('Say it straight', 'zl-acc-btn zl-reply-btn', function () { runStraightTalk(row, st); }, { 'aria-label': 'Say it straight: rewrite this reply in plain, literal sentences', 'data-zl-act': 'straight' });
    var tl = btn('English + ' + langLabel(effectiveTwoLaneLang()), 'zl-acc-btn zl-reply-btn', function () { runTwoLane(row, tl); }, { 'aria-label': 'Two-lane answer: show this reply in English and ' + langLabel(effectiveTwoLaneLang()) + ' side by side', 'data-zl-act': 'two-lane' });
    host.append(st, tl);
    row.dataset.zlAccessButtons = '1';
  }
  function lineText(v) {
    if (v == null) return '';
    if (typeof v === 'string') return v.trim();
    if (typeof v === 'number') return String(v);
    if (Array.isArray(v)) return v.map(lineText).filter(Boolean).join(' ');
    if (typeof v === 'object') return lineText(v.text || v.line || v.point || v.sentence || v.step || v.phrase || v.rewrite || v.plain || v.result || '');
    return '';
  }
  function extractStraight(res) {
    var r = res && res.result;
    var lines = [];
    var flags = {};
    function pushFlag(k, v) {
      if (v === undefined || v === null) return;
      var arr = Array.isArray(v) ? v : (typeof v === 'string' ? [v] : (typeof v === 'object' ? [v] : []));
      arr.forEach(function (it) {
        var s = typeof it === 'string' ? it.trim() : (it && typeof it === 'object' ? collapse(it.text || it.phrase || it.line || it.note || it.meaning || '') : '');
        if (s) { if (!flags[k]) flags[k] = []; flags[k].push(s); }
      });
    }
    function collectFlags(o) {
      if (!o || typeof o !== 'object') return;
      ['idioms', 'idiom', 'metaphors', 'metaphor', 'sarcasm', 'vague_hints', 'vague', 'hints', 'flags', 'notes'].forEach(function (k) {
        if (o[k] !== undefined) {
          if (k === 'flags' && o[k] && typeof o[k] === 'object' && !Array.isArray(o[k])) {
            Object.keys(o[k]).forEach(function (kk) { pushFlag(kk, o[k][kk]); });
          } else pushFlag(k, o[k]);
        }
      });
    }
    function fromValue(v) {
      if (typeof v === 'string') return v.split(/\n+/).map(function (s) { return s.replace(/^\s*(?:[-*]|\d+[.)])\s*/, '').trim(); }).filter(Boolean);
      if (Array.isArray(v)) return v.map(lineText).filter(Boolean);
      return [];
    }
    if (typeof r === 'string') lines = fromValue(r);
    else if (Array.isArray(r)) lines = fromValue(r);
    else if (r && typeof r === 'object') {
      collectFlags(r);
      var cands = [r.lines, r.points, r.steps, r.plain, r.straight, r.rewrite, r.rewritten, r.text, r.result];
      for (var i = 0; i < cands.length && !lines.length; i++) lines = fromValue(cands[i]);
    }
    if (!lines.length && res) {
      if (Array.isArray(res.lines)) lines = fromValue(res.lines);
      if (!lines.length && typeof res.text === 'string') lines = fromValue(res.text);
      collectFlags(res);
    }
    return { lines: lines.slice(0, 16), flags: flags };
  }
  function setStraightVisible(row, show) {
    var block = row.querySelector('.zl-st-block'); if (!block) return;
    var hasLines = block.dataset.zlHasLines === '1';
    var visible = !!show && hasLines;
    block.hidden = !visible;
    row.classList.toggle('zl-st-on', visible);
    var status = block.querySelector('.zl-st-status');
    if (status) status.textContent = visible ? 'Straight Talk shown. Original reply hidden.' : 'Original reply shown.';
    var orig = block.querySelector('.zl-st-original');
    if (orig) orig.setAttribute('aria-expanded', visible ? 'true' : 'false');
  }
  function runStraightTalk(row, trigger) {
    var existing = row.querySelector('.zl-st-block');
    if (existing) {
      var show = existing.hidden || !row.classList.contains('zl-st-on');
      setStraightVisible(row, show);
      return;
    }
    var text = rowRawText(row);
    if (!text) { zlToast('Nothing to rewrite yet.'); return; }
    if (trigger) { trigger.disabled = true; trigger.setAttribute('aria-busy', 'true'); }
    zlApi('rewrite', { kind: 'straight_talk', text: text }).then(function (res) {
      if (trigger) { trigger.disabled = false; trigger.removeAttribute('aria-busy'); }
      if (!row.isConnected) return;
      renderStraightBlock(row, res || {}, extractStraight(res || {}));
    });
  }
  function renderStraightBlock(row, res, parsed) {
    var body = row.querySelector('.ai-body'); if (!body) return;
    var old = row.querySelector('.zl-st-block'); if (old) old.remove();
    var block = el('section', 'zl-st-block');
    block.setAttribute('aria-label', 'Straight Talk version');
    block.dataset.zlHasLines = parsed.lines.length ? '1' : '0';
    var head = el('div', 'zl-st-head');
    head.append(el('span', 'zl-st-kicker', 'Straight Talk'), el('span', 'zl-st-note', 'Short, literal sentences.'));
    block.appendChild(head);
    if (parsed.lines.length) {
      var ol = el('ol', 'zl-st-list');
      parsed.lines.forEach(function (line) { ol.appendChild(el('li', 'zl-st-item', line)); });
      block.appendChild(ol);
    } else {
      var fb = (res && (res.note || res.message)) ? String(res.note || res.message) : 'Straight Talk is not available right now. Your original reply is unchanged.';
      block.appendChild(el('p', 'zl-st-fallback', fb));
    }
    var flagKeys = Object.keys(parsed.flags || {});
    if (flagKeys.length) {
      var fwrap = el('div', 'zl-st-flags');
      fwrap.appendChild(el('div', 'zl-st-flags-title', 'Flagged phrasing'));
      flagKeys.forEach(function (k) {
        var label = k.replace(/_/g, ' ');
        var ul = el('ul', 'zl-st-flag-list');
        parsed.flags[k].slice(0, 6).forEach(function (item) { ul.appendChild(el('li', null, label + ': ' + item)); });
        fwrap.appendChild(ul);
      });
      block.appendChild(fwrap);
    }
    var foot = el('div', 'zl-st-foot');
    var origBtn = btn('Show original', 'zl-acc-btn zl-st-original', function () {
      setStraightVisible(row, false);
      try { var tx = row.querySelector('.ai-text'); if (tx) tx.focus({ preventScroll: true }); } catch (e) {}
    }, { 'aria-label': 'Show the original reply', 'aria-expanded': 'true' });
    foot.appendChild(origBtn);
    var status = el('p', 'zl-st-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    block.append(foot, status);
    var tx = row.querySelector('.ai-text');
    if (tx && tx.parentNode === body) body.insertBefore(block, tx.nextSibling); else body.appendChild(block);
    if (block.dataset.zlHasLines === '1') {
      setStraightVisible(row, true);
      status.textContent = 'Straight Talk ready.';
    } else {
      block.hidden = false;
      row.classList.remove('zl-st-on');
    }
  }
  function asText(v) {
    if (v == null) return '';
    if (typeof v === 'string') return v.trim();
    if (typeof v === 'number') return String(v);
    if (Array.isArray(v)) return v.map(asText).filter(Boolean).join('\n');
    if (typeof v === 'object') return asText(v.text || v.en || v.original || v.translation || v.other || v.content || v.paragraph || '');
    return '';
  }
  function splitParas(text) {
    var raw = String(text == null ? '' : text).replace(/\r\n?/g, '\n').trim();
    if (!raw) return [];
    var parts = raw.split(/\n\s*\n+/).map(function (s) { return s.trim(); }).filter(Boolean);
    if (parts.length <= 1) parts = raw.split(/\n+/).map(function (s) { return s.trim(); }).filter(Boolean);
    return parts;
  }
  function normalizePairList(arr, lang) {
    var out = [];
    if (!Array.isArray(arr) || !arr.length) return out;
    var allStrings = arr.every(function (x) { return typeof x === 'string'; });
    if (allStrings) {
      if (arr.length >= 2 && arr.length % 2 === 0) {
        for (var i = 0; i + 1 < arr.length; i += 2) out.push({ en: arr[i].trim(), other: arr[i + 1].trim() });
      } else {
        out.push({ en: arr[0].trim(), other: '' });
        for (var j = 1; j < arr.length; j++) out.push({ en: '', other: arr[j].trim() });
      }
      return out;
    }
    arr.forEach(function (item) {
      if (item == null) return;
      if (typeof item === 'string') { out.push({ en: item.trim(), other: '' }); return; }
      if (Array.isArray(item)) { out.push({ en: asText(item[0]), other: asText(item[1]) }); return; }
      if (typeof item !== 'object') return;
      var en = null, other = null;
      if (item.en !== undefined) en = item.en;
      else if (item.english !== undefined) en = item.english;
      else if (item.original !== undefined) en = item.original;
      else if (item.source !== undefined) en = item.source;
      else if (item.left !== undefined) en = item.left;
      if (lang && item[lang] !== undefined) other = item[lang];
      else if (item.translated !== undefined) other = item.translated;
      else if (item.translation !== undefined) other = item.translation;
      else if (item.target !== undefined) other = item.target;
      else if (item.other !== undefined) other = item.other;
      else if (item.right !== undefined) other = item.right;
      else if (item.local !== undefined) other = item.local;
      else if (item.text2 !== undefined) other = item.text2;
      if (en === null && item.text !== undefined) en = item.text;
      if (other === null && item.text !== undefined && en !== null) other = item.text;
      var enS = asText(en === null ? '' : en);
      var otS = asText(other === null ? '' : other);
      if (enS || otS) out.push({ en: enS, other: otS });
    });
    return out;
  }
  function collectTermsInto(terms, src, lang) {
    if (!src) return;
    if (Array.isArray(src)) {
      src.forEach(function (t) {
        if (!t) return;
        if (typeof t === 'string') {
          var parts = t.split(/\s*[:\-]\s+|\s+-\s+/);
          if (parts.length > 1) terms.push({ term: parts[0].trim(), meaning: parts.slice(1).join(' - ').trim() });
          return;
        }
        if (Array.isArray(t)) { var a = asText(t[0]); if (a) terms.push({ term: a, meaning: asText(t[1]) }); return; }
        if (typeof t === 'object') {
          var term = asText(t.term || t.word || t.en || t.english || t.source || t.phrase || '');
          var meaning = asText(t.meaning || t.translation || t.gloss || t.definition || t.note || (lang && t[lang]) || t.target || t.other || '');
          if (term) terms.push({ term: term, meaning: meaning });
        }
      });
    } else if (typeof src === 'object') {
      Object.keys(src).forEach(function (k) {
        var v = src[k];
        if (typeof v === 'string' || Array.isArray(v)) terms.push({ term: k, meaning: asText(v) });
      });
    }
  }
  function extractTwoLane(res, lang, origText) {
    var r = res ? res.result : null;
    var pairs = [], note = '', terms = [], fallback = !!(res && res.fallback);
    var origParas = splitParas((res && res.original) || origText || '');
    function collect(o) {
      if (!o || typeof o !== 'object') return false;
      if (o.terms) collectTermsInto(terms, o.terms, lang);
      if (o.glossary) collectTermsInto(terms, o.glossary, lang);
      var enKeys = ['en', 'english', 'original', 'source'];
      var otherKeys = [lang, 'translated', 'translation', 'other', 'target', 'local'];
      var ek = null, ok = null;
      for (var i = 0; i < enKeys.length; i++) { if (o[enKeys[i]] !== undefined && o[enKeys[i]] !== null) { ek = enKeys[i]; break; } }
      for (var j = 0; j < otherKeys.length; j++) { if (otherKeys[j] && o[otherKeys[j]] !== undefined && o[otherKeys[j]] !== null) { ok = otherKeys[j]; break; } }
      if (ek && ok && typeof o[ek] === 'string' && typeof o[ok] === 'string' && (o[ek].trim() || o[ok].trim())) {
        var ap = splitParas(o[ek]), bp = splitParas(o[ok]);
        var n = Math.max(ap.length, bp.length);
        for (var k = 0; k < n; k++) pairs.push({ en: ap[k] || '', other: bp[k] || '' });
        return true;
      }
      var lists = [o.pairs, o.lanes, o.rows, o.paragraphs, o.lines, o.aligned, o.items];
      for (var l = 0; l < lists.length; l++) {
        if (Array.isArray(lists[l])) {
          var ps = normalizePairList(lists[l], lang);
          if (ps.length) { for (var p = 0; p < ps.length; p++) pairs.push(ps[p]); return true; }
        } else if (lists[l] && typeof lists[l] === 'object' && lists[l] !== o) {
          if (collect(lists[l])) return true;
        }
      }
      var singles = [o.translated, o.translation, o.other, o.target, lang ? o[lang] : undefined, o.text, o.rewrite];
      for (var s = 0; s < singles.length; s++) {
        if (typeof singles[s] === 'string' && singles[s].trim()) {
          var tp = splitParas(singles[s]);
          if (origParas.length && tp.length === origParas.length) {
            for (var x = 0; x < tp.length; x++) pairs.push({ en: origParas[x] || '', other: tp[x] });
          } else {
            pairs.push({ en: origParas.join('\n\n'), other: singles[s].trim() });
          }
          return true;
        }
      }
      return false;
    }
    if (r !== null && r !== undefined) {
      if (typeof r === 'string') {
        var rs = r.trim();
        if (rs && (rs.charAt(0) === '{' || rs.charAt(0) === '[')) {
          try {
            var parsed = JSON.parse(rs);
            if (Array.isArray(parsed)) { var np = normalizePairList(parsed, lang); for (var a = 0; a < np.length; a++) pairs.push(np[a]); }
            else if (parsed && typeof parsed === 'object') { collect(parsed); }
          } catch (e) {}
        }
        if (!pairs.length && rs && !fallback && rs.toLowerCase() !== 'unavailable') {
          var rp = splitParas(rs);
          if (origParas.length && rp.length === origParas.length) {
            for (var q = 0; q < rp.length; q++) pairs.push({ en: origParas[q], other: rp[q] });
          } else if (origParas.length && rp.length) {
            var maxN = Math.max(origParas.length, rp.length);
            for (var m = 0; m < maxN; m++) pairs.push({ en: origParas[m] || '', other: rp[m] || '' });
          } else {
            pairs.push({ en: (res && res.original) || origText || '', other: rs });
          }
        } else if (!pairs.length && rs && fallback) {
          note = (res && (res.note || res.message)) || (rs.length < 220 ? rs : '');
        }
      } else if (Array.isArray(r)) {
        var ar = normalizePairList(r, lang);
        for (var b = 0; b < ar.length; b++) pairs.push(ar[b]);
      } else if (typeof r === 'object') {
        if (!collect(r)) {
          var single = asText(r.text || r.translated || r.translation || (lang && r[lang]) || r.rewrite || '');
          if (single) {
            var sp = splitParas(single);
            if (origParas.length && sp.length === origParas.length) {
              for (var z = 0; z < sp.length; z++) pairs.push({ en: origParas[z], other: sp[z] });
            } else if (origParas.length) {
              var maxZ = Math.max(origParas.length, sp.length);
              for (var zz = 0; zz < maxZ; zz++) pairs.push({ en: origParas[zz] || '', other: sp[zz] || '' });
            } else {
              pairs.push({ en: '', other: single });
            }
          }
        }
      }
    }
    if (!pairs.length && res && Array.isArray(res.lines)) {
      var rl = normalizePairList(res.lines, lang);
      for (var c = 0; c < rl.length; c++) pairs.push(rl[c]);
    }
    if (!pairs.length && res && Array.isArray(res.pairs)) {
      var rp2 = normalizePairList(res.pairs, lang);
      for (var d = 0; d < rp2.length; d++) pairs.push(rp2[d]);
    }
    if (!terms.length) collectTermsInto(terms, (res && res.terms) || (res && res.glossary) || (r && r.terms) || (r && r.glossary), lang);
    if (!note && res && res.note) note = String(res.note);
    if (fallback && !note) note = (res && (res.message || res.text)) ? String(res.message || res.text) : '';
    var seen = {};
    terms = terms.filter(function (t) { var k = (t.term + '|' + t.meaning).toLowerCase(); if (seen[k]) return false; seen[k] = 1; return true; });
    return { pairs: pairs, terms: terms, note: note, fallback: fallback };
  }
  function promptTwoLaneLang(cb) {
    var modal = openDialog({ title: 'Two-Lane language', kicker: 'Two-Lane Answers' });
    var body = modal.body;
    body.textContent = '';
    body.appendChild(el('p', 'zl-acc-p', 'Choose the language to pair with English. Use a short code or a language name, like hi, es, fr, ta or Hindi.'));
    var inputId = uid('zl-lang-input');
    var lab = el('label', 'zl-acc-field', 'Home language');
    lab.setAttribute('for', inputId);
    var input = el('input', 'zl-acc-input');
    input.id = inputId; input.type = 'text'; input.maxLength = 30; input.autocomplete = 'off';
    input.value = prefs.two_lane_lang || 'hi';
    input.placeholder = 'hi';
    var msg = el('p', 'zl-acc-note');
    msg.setAttribute('role', 'status'); msg.setAttribute('aria-live', 'polite');
    var row = el('div', 'zl-acc-actions');
    var useBtn = btn('Use this language', 'zl-acc-btn is-primary', function () {
      var v = collapse(input.value);
      if (!v) { msg.textContent = 'Type a language first.'; input.focus(); return; }
      prefs.two_lane_lang = v; prefsKnown = true;
      applyAll();
      zlApi('prefs_set', { prefs: { two_lane_lang: v } });
      modal.close();
      if (typeof cb === 'function') cb(v);
    }, { 'aria-label': 'Use this language for Two-Lane Answers' });
    var cancel = btn('Cancel', 'zl-acc-btn', function () { modal.close(); }, { 'aria-label': 'Cancel language choice' });
    row.append(useBtn, cancel);
    body.append(lab, input, msg, row);
    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); useBtn.click(); } });
    setTimeout(function () { try { input.focus(); input.select(); } catch (e) {} }, 30);
  }
  function runTwoLane(row, trigger) {
    var existing = row.querySelector('.zl-tl-block');
    if (existing) {
      var show = existing.hidden;
      existing.hidden = !show;
      if (trigger) trigger.setAttribute('aria-expanded', show ? 'true' : 'false');
      var st = existing.querySelector('.zl-tl-status');
      if (st) st.textContent = show ? 'Two-Lane answer shown.' : 'Two-Lane answer hidden.';
      return;
    }
    var text = rowRawText(row);
    if (!text) { zlToast('Nothing to translate yet.'); return; }
    var lang = prefs.two_lane_lang || '';
    if (!lang) {
      promptTwoLaneLang(function (chosen) {
        updateTwoLaneLabels();
        fetchTwoLane(row, trigger, chosen, text);
      });
      return;
    }
    fetchTwoLane(row, trigger, lang, text);
  }
  function fetchTwoLane(row, trigger, lang, text) {
    if (trigger) { trigger.disabled = true; trigger.setAttribute('aria-busy', 'true'); }
    zlApi('rewrite', { kind: 'two_lane', text: text, lang: lang }).then(function (res) {
      if (trigger) { trigger.disabled = false; trigger.removeAttribute('aria-busy'); if (trigger.isConnected) trigger.setAttribute('aria-expanded', 'true'); }
      if (!row.isConnected) return;
      renderTwoLaneBlock(row, res || {}, lang, text);
    });
  }
  function renderTwoLaneBlock(row, res, lang, origText) {
    var body = row.querySelector('.ai-body'); if (!body) return;
    var old = row.querySelector('.zl-tl-block'); if (old) old.remove();
    var data = extractTwoLane(res, lang, origText);
    var block = el('section', 'zl-tl-block');
    block.setAttribute('aria-label', 'Two-Lane answer in English and ' + langLabel(lang));
    var head = el('div', 'zl-tl-head');
    head.appendChild(el('span', 'zl-tl-kicker', 'Two-Lane Answers'));
    head.appendChild(el('span', 'zl-tl-title', 'English + ' + langLabel(lang)));
    var hideBtn = btn('Hide', 'zl-acc-btn zl-tl-hide', function () {
      block.hidden = true;
      var t = row.querySelector('[data-zl-act="two-lane"]');
      if (t) t.setAttribute('aria-expanded', 'false');
      var s = block.querySelector('.zl-tl-status');
      if (s) s.textContent = 'Two-Lane answer hidden.';
    }, { 'aria-label': 'Hide the two-lane answer' });
    head.appendChild(hideBtn);
    block.appendChild(head);
    if (data.pairs.length) {
      var grid = el('div', 'zl-tl-grid');
      data.pairs.forEach(function (pair, idx) {
        var r = el('div', 'zl-tl-row');
        var c1 = el('div', 'zl-tl-cell zl-tl-en');
        c1.appendChild(el('span', 'zl-tl-tag', 'English'));
        c1.appendChild(el('p', 'zl-tl-text' + (pair.en ? '' : ' is-empty'), pair.en || '(No English line returned for this paragraph.)'));
        var c2 = el('div', 'zl-tl-cell zl-tl-other');
        c2.appendChild(el('span', 'zl-tl-tag', langLabel(lang)));
        c2.appendChild(el('p', 'zl-tl-text' + (pair.other ? '' : ' is-empty'), pair.other || '(No ' + langLabel(lang) + ' line returned for this paragraph.)'));
        r.append(c1, c2);
        grid.appendChild(r);
      });
      block.appendChild(grid);
    }
    if (data.terms.length) {
      var tw = el('div', 'zl-tl-terms');
      tw.appendChild(el('h3', 'zl-tl-terms-title', 'Key terms'));
      var ul = el('ul', 'zl-tl-term-list');
      data.terms.forEach(function (t) {
        var li = el('li', 'zl-tl-term');
        var tb = btn(t.term, 'zl-acc-btn zl-tl-term-btn', function () {
          doSpeak(t.term + (t.meaning ? '. ' + t.meaning : ''), { speed: 0.9, lang: langSpeak(lang) });
        }, { 'aria-label': 'Hear term: ' + t.term + (t.meaning ? '. ' + t.meaning : '') });
        li.appendChild(tb);
        if (t.meaning) li.appendChild(el('span', 'zl-tl-term-def', t.meaning));
        ul.appendChild(li);
      });
      tw.appendChild(ul);
      block.appendChild(tw);
    }
    var status = el('p', 'zl-tl-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    block.appendChild(status);
    if (!data.pairs.length || data.fallback) {
      var msg = data.note || (data.fallback ? 'Two-lane translation is not available right now.' : '') ||
        'Two-lane translation is not available right now. The original reply stays in English below.';
      block.appendChild(el('p', 'zl-tl-note', msg));
      status.textContent = 'Two-Lane answer unavailable. ' + msg;
    } else {
      status.textContent = 'Two-Lane answer ready in English and ' + langLabel(lang) + '.';
    }
    if (res && res.ok === false) {
      block.appendChild(el('p', 'zl-tl-note', 'Two-lane translation could not be loaded right now. Your original reply is unchanged.'));
    }
    var tx = row.querySelector('.ai-text');
    var anchor = tx;
    if (tx) {
      var stb = row.querySelector('.zl-st-block');
      if (stb && stb.parentNode === body) anchor = stb;
    }
    if (anchor && anchor.parentNode === body) body.insertBefore(block, anchor.nextSibling); else body.appendChild(block);
  }

  /* ------------------------------------------------------------------ *
   * 6. Focus Lane
   * ------------------------------------------------------------------ */
  function lessonSteps(row, opts) {
    var lesson = rowLesson(row, opts);
    if (!lesson) return [];
    var cands = [lesson.steps, lesson.math_steps, lesson.visual && lesson.visual.steps, lesson.block && lesson.block.steps];
    for (var i = 0; i < cands.length; i++) {
      var arr = cands[i];
      if (!Array.isArray(arr) || !arr.length) continue;
      var out = [];
      arr.forEach(function (it) {
        if (it == null) return;
        if (typeof it === 'string') { var s = it.trim(); if (s) out.push(s); return; }
        if (typeof it === 'object') {
          var a = collapse(String(it.label || it.step || it.title || it.text || ''));
          var b = collapse(String(it.detail || it.why || it.note || it.prompt || ''));
          var line = a && b ? a + ': ' + b : (a || b);
          if (line) out.push(line);
        }
      });
      if (out.length >= 2) return out.slice(0, 8);
      if (out.length === 1) return out;
    }
    return [];
  }
  function splitLongChunk(text, maxLen) {
    var t = collapse(text);
    if (t.length <= maxLen) return [t];
    var sents = [];
    try {
      var m = t.match(/[^.!?]+[.!?]+(?=\s|$)|[^.!?]+$/g);
      if (m && m.length) sents = m.map(function (x) { return x.trim(); }).filter(Boolean);
    } catch (e) {}
    if (!sents.length) sents = [t];
    var out = [], cur = '';
    sents.forEach(function (s) {
      if (cur && (cur + ' ' + s).length > maxLen) { out.push(cur); cur = s; }
      else cur = cur ? cur + ' ' + s : s;
    });
    if (cur) out.push(cur);
    return out;
  }
  function paragraphsFromRow(row) {
    var tx = row.querySelector('.ai-text');
    var blocks = [];
    if (tx) {
      var sel = '.rt-p, .rt-li, .rt-h, .rt-h1, .rt-h2, .rt-h3, .rt-h4, p, li, h1, h2, h3, h4, h5, h6, blockquote, pre';
      var nodes = Array.prototype.slice.call(tx.querySelectorAll(sel)).filter(function (n) {
        var par = n.parentElement;
        if (!par || par === tx) return true;
        try { return !par.closest(sel); } catch (e) { return true; }
      });
      nodes.forEach(function (n) {
        var t = nodePlain(n);
        if (!t) return;
        if (/^rt-?h/.test(n.className || '') || /^H[1-6]$/.test(n.tagName || '')) { blocks.push(t.replace(/[:\s]+$/, '') + '.'); return; }
        blocks.push(t);
      });
      if (!blocks.length) blocks = splitParas(nodePlain(tx));
    }
    var expanded = [];
    blocks.forEach(function (b) { splitLongChunk(b, 360).forEach(function (c) { if (c) expanded.push(c); }); });
    if (expanded.length > 10) {
      var head = expanded.slice(0, 9);
      head.push(expanded.slice(9).join(' '));
      expanded = head;
    }
    return expanded.filter(Boolean);
  }
  function deriveFocusSteps(row, opts) {
    var ls = lessonSteps(row, opts);
    var ps = paragraphsFromRow(row);
    if (ls.length >= 2) return ls;
    if (ps.length >= 2) return ps;
    if (ls.length) return ls;
    if (ps.length) return ps;
    var all = collapse(rowVisibleText(row));
    return all ? splitLongChunk(all, 360).slice(0, 10) : [];
  }
  function readingTimeLabel(text) {
    var words = String(text || '').trim().split(/\s+/).filter(Boolean).length;
    if (!words) return 'quick read';
    // Accessible pace: about 130 words per minute plus a short pause for long steps.
    var sec = Math.max(5, Math.round((words / 2.2 + (words > 60 ? 5 : 0)) / 5) * 5);
    if (words <= 8) return 'under 10 sec read';
    if (sec < 60) return 'about ' + sec + ' sec read';
    var mins = Math.floor(sec / 60), rest = sec % 60;
    if (rest >= 15) return 'about ' + mins + ' min ' + rest + ' sec read';
    return 'about ' + (mins + (rest > 0 ? 0.5 : 0)).toString().replace('.5', ' and a half') + ' min read';
  }
  function cleanupFocusCard(card) {
    if (!card) return;
    var st = card._zlState;
    if (st) {
      if (st.breakTimer) { clearInterval(st.breakTimer); st.breakTimer = 0; }
      if (st.advanceTimer) { clearTimeout(st.advanceTimer); st.advanceTimer = 0; }
    }
  }
  function unmountAllFocusCards() {
    Array.prototype.forEach.call(document.querySelectorAll('#thread .zl-focus-card'), function (card) {
      cleanupFocusCard(card); if (card.parentNode) card.parentNode.removeChild(card);
    });
    Array.prototype.forEach.call(document.querySelectorAll('#thread .msg.ai'), function (row) {
      row.classList.remove('zl-focus-row', 'zl-focus-reveal');
    });
  }
  function syncFocusCards() {
    if (!prefs.focus_lane) { unmountAllFocusCards(); return; }
    var rows = document.querySelectorAll('#thread .msg.ai:not(.is-working):not(.streaming-answer)');
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].dataset.zlAccessMounted === '1' || rows[i].querySelector('.ai-text')) mountFocusCardIfNeeded(rows[i]);
    }
  }
  function mountFocusCardIfNeeded(row) {
    if (!row || row.querySelector('.zl-focus-card')) return;
    if (row.dataset.zlFocusSkip === '1') return;
    if (!row.querySelector('.ai-text') || isBusyRow(row)) return;
    var steps = deriveFocusSteps(row, {});
    var plain = collapse(rowVisibleText(row));
    var words = plain.split(/\s+/).filter(Boolean).length;
    var substantive = (steps.length >= 2) || (words >= 25);
    if (!substantive || !steps.length) { row.dataset.zlFocusSkip = '1'; return; }
    buildFocusCard(row, steps);
  }
  function buildFocusCard(row, steps) {
    var body = row.querySelector('.ai-body'); if (!body) return;
    var card = el('section', 'zl-focus-card');
    card.setAttribute('aria-label', 'Focus Lane micro-task');
    var st = { steps: steps, index: 0, done: {}, finished: false, breakTimer: 0, advanceTimer: 0 };
    card._zlState = st;
    row.classList.add('zl-focus-row');

    var head = el('div', 'zl-focus-head');
    head.appendChild(el('span', 'zl-focus-kicker', 'Focus Lane'));
    var count = el('span', 'zl-focus-count');
    head.appendChild(count);
    var time = el('span', 'zl-focus-time');
    head.appendChild(time);
    card.appendChild(head);
    var dots = el('div', 'zl-focus-dots');
    dots.setAttribute('aria-hidden', 'true');
    card.appendChild(dots);
    var txt = el('div', 'zl-focus-text');
    txt.tabIndex = 0;
    card.appendChild(txt);
    var support = el('div', 'zl-focus-support');
    support.hidden = true;
    card.appendChild(support);
    var controls = el('div', 'zl-focus-controls');
    var backBtn = btn('Back', 'zl-acc-btn', function () { go(-1); }, { 'aria-label': 'Previous step' });
    var doneBtn = btn('Done', 'zl-acc-btn is-primary', function () { markDone(); }, { 'aria-label': 'Mark this step done' });
    var nextBtn = btn('Next', 'zl-acc-btn', function () { go(1); }, { 'aria-label': 'Next step' });
    controls.append(backBtn, doneBtn, nextBtn);
    card.appendChild(controls);
    var tools = el('div', 'zl-focus-tools');
    var stuckBtn = btn("I'm stuck", 'zl-acc-btn', onStuck, { 'aria-label': "I'm stuck on this step" });
    var parkBtn = btn('Park it', 'zl-acc-btn', onParkOpen, { 'aria-label': 'Park this step for later' });
    var breakBtn = btn('Break 60s', 'zl-acc-btn', onBreak, { 'aria-label': 'Take a 60 second calm break', pressed: false });
    var trayBtn = btn('Parked (' + parkedCount() + ')', 'zl-acc-btn zl-focus-parked-btn', openParkedTray, { 'aria-label': 'Open parked tray', 'data-zl-parked-count': '1' });
    var fullBtn = btn('Show full reply', 'zl-acc-btn', function () {
      var on = !row.classList.contains('zl-focus-reveal');
      row.classList.toggle('zl-focus-reveal', on);
      fullBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      fullBtn.textContent = on ? 'Hide full reply' : 'Show full reply';
      say(on ? 'Full reply shown.' : 'Focus step shown.');
    }, { 'aria-label': 'Show or hide the full reply text', pressed: false });
    tools.append(stuckBtn, parkBtn, breakBtn, trayBtn, fullBtn);
    card.appendChild(tools);
    var live = el('div', 'zl-focus-live');
    live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite'); live.setAttribute('aria-atomic', 'true');
    card.appendChild(live);

    function say(msg) {
      try { live.textContent = ''; setTimeout(function () { if (live.isConnected) live.textContent = String(msg || ''); }, 30); } catch (e) {}
    }
    function currentStep() { return steps[clamp(st.index, 0, steps.length - 1)] || ''; }
    function paint() {
      var total = steps.length;
      var finished = !!st.finished;
      count.textContent = finished ? 'All ' + total + ' steps done' : ('Step ' + (st.index + 1) + ' of ' + total);
      time.textContent = finished ? 'Complete' : readingTimeLabel(currentStep());
      txt.textContent = finished ? ('All ' + total + ' steps done. You worked through this reply one step at a time.') : currentStep();
      txt.classList.toggle('is-done', !finished && !!st.done[st.index]);
      dots.textContent = '';
      for (var i = 0; i < total; i++) {
        var d = el('span', 'zl-focus-dot' + (i === st.index && !finished ? ' is-current' : '') + (st.done[i] ? ' is-done' : ''));
        d.setAttribute('aria-hidden', 'true');
        dots.appendChild(d);
      }
      backBtn.disabled = (st.index <= 0 && !finished);
      nextBtn.disabled = finished || st.index >= total - 1;
      doneBtn.disabled = finished;
      doneBtn.setAttribute('aria-pressed', (!finished && !!st.done[st.index]) ? 'true' : 'false');
      doneBtn.classList.toggle('is-done', !finished && !!st.done[st.index]);
      doneBtn.textContent = (!finished && st.done[st.index]) ? 'Done' : 'Done';
      trayBtn.textContent = 'Parked (' + parkedCount() + ')';
    }
    function clearAdvance() { if (st.advanceTimer) { clearTimeout(st.advanceTimer); st.advanceTimer = 0; } }
    function go(dir) {
      clearAdvance();
      if (st.finished) {
        if (dir < 0) { st.finished = false; st.index = steps.length - 1; paint(); say('Back to step ' + steps.length + ' of ' + steps.length + '.'); }
        return;
      }
      var ni = st.index + dir;
      if (ni < 0 || ni >= steps.length) return;
      st.index = ni;
      paint();
      say('Step ' + (st.index + 1) + ' of ' + steps.length + '.');
    }
    function markDone() {
      if (st.finished) return;
      var at = st.index;
      st.done[at] = true;
      paint();
      if (at < steps.length - 1) {
        say('Step ' + (at + 1) + ' done.');
        clearAdvance();
        st.advanceTimer = setTimeout(function () {
          st.advanceTimer = 0;
          if (!card.isConnected || st.finished || st.index !== at) return;
          st.index = at + 1;
          paint();
          say('Step ' + (st.index + 1) + ' of ' + steps.length + '.');
        }, 500);
      } else {
        st.finished = true;
        paint();
        say('All ' + steps.length + ' steps done. Nice work.');
      }
    }
    function openSupport(content) {
      support.textContent = '';
      support.appendChild(content);
      support.hidden = false;
    }
    function stopBreak(silent) {
      if (st.breakTimer) { clearInterval(st.breakTimer); st.breakTimer = 0; }
      breakBtn.setAttribute('aria-pressed', 'false');
      breakBtn.textContent = 'Break 60s';
      if (!silent) support.hidden = true;
    }
    function onStuck() {
      var q = currentStep();
      var box = el('div', 'zl-focus-stuck-box');
      var p = el('p', 'zl-focus-support-msg', 'Stuck is part of learning. Reread the first sentence of this step, then ask for one small hint.');
      var actions = el('div', 'zl-focus-support-actions');
      var hintBtn = btn('Ask Zivo for one hint', 'zl-acc-btn is-primary', function () {
        var idx = st.finished ? steps.length : st.index + 1;
        askZivo("I'm stuck on step " + idx + ' of ' + steps.length + ': "' + currentStep() + '". Give me one small hint, not the answer.');
      }, { 'aria-label': 'Ask Zivo for one hint on this step' });
      var closeBtn = btn('Close', 'zl-acc-btn', function () { support.hidden = true; }, { 'aria-label': 'Close the stuck help' });
      actions.append(hintBtn, closeBtn);
      box.append(p, actions);
      openSupport(box);
      say('Stuck noted. Take your time.');
      var mid = rowMessageId(row);
      var lesson = rowLesson(row, {});
      var payload = {};
      if (mid !== undefined) payload.message_id = mid;
      if (lesson && lesson.objective) payload.objective = String(lesson.objective).slice(0, 160);
      zlApi('stuck', payload).then(function (res) {
        if (!res) return;
        var msg = res.message || res.text || res.followup || '';
        if (typeof msg === 'string' && msg.trim() && p.isConnected) p.textContent = msg.trim();
      });
    }
    function onParkOpen() {
      var box = el('div', 'zl-focus-park-box');
      var qId = uid('zl-park-q'), wId = uid('zl-park-w');
      var qLab = el('label', 'zl-acc-field', 'What do you want to come back to?');
      qLab.setAttribute('for', qId);
      var qIn = el('textarea', 'zl-acc-input zl-acc-textarea');
      qIn.id = qId; qIn.rows = 2; qIn.maxLength = 600;
      qIn.value = currentStep().length > 220 ? currentStep().slice(0, 217) + '...' : currentStep();
      var wLab = el('label', 'zl-acc-field', 'Why park it? (optional)');
      wLab.setAttribute('for', wId);
      var wIn = el('input', 'zl-acc-input');
      wIn.id = wId; wIn.type = 'text'; wIn.maxLength = 160; wIn.placeholder = 'Too many steps right now';
      var actions = el('div', 'zl-focus-support-actions');
      var save = btn('Save to parked tray', 'zl-acc-btn is-primary', function () {
        parkQuestion(qIn.value, wIn.value);
        support.hidden = true;
        say('Parked. Find it in your parked tray.');
        zlToast('Parked. It is waiting in your parked tray.');
        trayBtn.textContent = 'Parked (' + parkedCount() + ')';
      }, { 'aria-label': 'Save this step to the parked tray' });
      var cancel = btn('Cancel', 'zl-acc-btn', function () { support.hidden = true; }, { 'aria-label': 'Cancel parking this step' });
      actions.append(save, cancel);
      box.append(qLab, qIn, wLab, wIn, actions);
      openSupport(box);
      setTimeout(function () { try { qIn.focus(); } catch (e) {} }, 30);
    }
    function onBreak() {
      if (st.breakTimer) { stopBreak(false); say('Break stopped.'); return; }
      var stepAtBreak = currentStep();
      var box = el('div', 'zl-focus-break-box');
      box.appendChild(el('p', 'zl-focus-support-msg', 'Break for 60 seconds. Unclench your shoulders. Breathe in, breathe out.'));
      var timeEl = el('div', 'zl-break-time', '0:60');
      timeEl.setAttribute('role', 'timer');
      var bar = el('div', 'zl-break-bar');
      bar.setAttribute('aria-hidden', 'true');
      var fill = el('div', 'zl-break-fill');
      bar.appendChild(fill);
      var actions = el('div', 'zl-focus-support-actions');
      var endBtn = btn('End break early', 'zl-acc-btn', function () { stopBreak(false); say('Break stopped.'); }, { 'aria-label': 'End the break early' });
      var parkNow = btn('Park this step now', 'zl-acc-btn', function () {
        stopBreak(false); support.hidden = true;
        parkQuestion(stepAtBreak, 'Break timer');
        say('Step parked in your parked tray.');
        trayBtn.textContent = 'Parked (' + parkedCount() + ')';
      }, { 'aria-label': 'Park this step now' });
      actions.append(endBtn, parkNow);
      box.append(timeEl, bar, actions);
      openSupport(box);
      breakBtn.setAttribute('aria-pressed', 'true');
      breakBtn.textContent = 'Stop break';
      say('Break started. 60 seconds.');
      var left = 60;
      st.breakTimer = setInterval(function () {
        if (!card.isConnected) { stopBreak(true); return; }
        left -= 1;
        if (left > 0) {
          timeEl.textContent = '0:' + (left < 10 ? '0' + left : String(left));
          try { fill.style.width = Math.round((60 - left) / 60 * 100) + '%'; } catch (e) {}
          return;
        }
        stopBreak(true);
        parkQuestion(stepAtBreak, 'Break timer');
        trayBtn.textContent = 'Parked (' + parkedCount() + ')';
        var doneBox = el('div', 'zl-focus-break-done');
        doneBox.appendChild(el('p', 'zl-focus-support-msg', 'Break finished. Step parked. Come back when you are ready.'));
        var acts = el('div', 'zl-focus-support-actions');
        acts.appendChild(btn('Resume this step', 'zl-acc-btn is-primary', function () { support.hidden = true; }, { 'aria-label': 'Resume this step' }));
        acts.appendChild(btn('Open parked tray', 'zl-acc-btn', openParkedTray, { 'aria-label': 'Open parked tray' }));
        doneBox.appendChild(acts);
        openSupport(doneBox);
        say('Break finished. Your step is saved in the parked tray.');
        zlToast('Break finished. Your step is parked.');
      }, 1000);
      try { fill.style.width = '0%'; } catch (e) {}
    }
    paint();
    var tx = row.querySelector('.ai-text');
    if (tx && tx.parentNode === body) body.insertBefore(card, tx.nextSibling); else body.appendChild(card);
  }

  /* ---------- Parked tray modal ---------- */
  var parkedTrayBody = null;
  var parkedTrayModal = null;
  function fillParkedTray(body) {
    body.textContent = '';
    var items = allParked();
    body.appendChild(el('p', 'zl-acc-p', 'Questions and steps you parked. Pick one up when you are ready; nothing is lost and nothing is timed.'));
    if (!items.length) {
      body.appendChild(el('p', 'zl-acc-empty', 'Nothing parked yet. Use Park it on a Focus Lane step or a Detour card and it will wait here.'));
      return;
    }
    var list = el('ul', 'zl-tray-list');
    items.forEach(function (it) {
      var li = el('li', 'zl-tray-item');
      li.appendChild(el('div', 'zl-tray-q', it.question));
      if (it.why) li.appendChild(el('div', 'zl-tray-why', 'Why: ' + it.why));
      var acts = el('div', 'zl-tray-actions');
      acts.appendChild(btn('Answer now', 'zl-acc-btn is-primary', function () {
        var q = it.question;
        if (parkedTrayModal) parkedTrayModal.close();
        askZivo(q);
      }, { 'aria-label': 'Answer this parked question now: ' + it.question.slice(0, 80) }));
      acts.appendChild(btn('Done', 'zl-acc-btn', function () { resolveParked(it, 'done'); }, { 'aria-label': 'Mark this parked item done' }));
      acts.appendChild(btn('Dismiss', 'zl-acc-btn', function () { resolveParked(it, 'dismiss'); }, { 'aria-label': 'Dismiss this parked item' }));
      li.appendChild(acts);
      list.appendChild(li);
    });
    body.appendChild(list);
  }
  function resolveParked(it, action) {
    if (it.local || !it.id) {
      localParked = localParked.filter(function (x) { return x !== it && !(x.question === it.question && x.why === it.why); });
      if (it.id) serverParked = serverParked.filter(function (x) { return String(x.id) !== String(it.id); });
    } else {
      serverParked = serverParked.filter(function (x) { return String(x.id) !== String(it.id); });
    }
    updateParkedCounts();
    refreshParkedTray();
    if (it.id) {
      zlApi('park_action', { id: it.id, action: action }).then(function (res) {
        if (res && res.state && Array.isArray(res.state.parked)) { syncParkedFromState(res.state.parked); updateParkedCounts(); refreshParkedTray(); }
        else if (res && res.ok) { try { var z = ZL(); if (z && typeof z.refreshState === 'function') z.refreshState(); } catch (e) {} }
      });
    }
  }
  function refreshParkedTray() {
    if (parkedTrayBody && parkedTrayBody.isConnected) fillParkedTray(parkedTrayBody);
  }
  function openParkedTray() {
    if (parkedTrayBody && parkedTrayBody.isConnected && parkedTrayModal) { try { parkedTrayModal.close(); } catch (e) {} }
    var m = openDialog({ title: 'Parked tray', kicker: 'Focus Lane', wide: true });
    parkedTrayModal = m;
    parkedTrayBody = m.body;
    fillParkedTray(m.body);
  }

  /* ------------------------------------------------------------------ *
   * 7. Sound It Out + tricky words tray
   * ------------------------------------------------------------------ */
  var soundState = null;
  var lastSoundWordAt = 0;
  function syllableSplit(word) {
    var orig = String(word || '').trim();
    if (!orig) return [];
    var m = orig.match(/^([^A-Za-z]*)([A-Za-z][A-Za-z'-]*)([^A-Za-z]*)$/);
    var core = m ? m[2] : orig;
    var parts = core.split('-');
    if (parts.length > 1) {
      var allHyphen = [];
      parts.forEach(function (p) { syllableSplit(p).forEach(function (c) { allHyphen.push(c); }); });
      return allHyphen;
    }
    if (/'/.test(core)) return [core];
    if (core.length <= 3) return [core];
    var w = core.toLowerCase();
    function isV(c) { return 'aeiouy'.indexOf(c) >= 0; }
    var silentE = w.length > 2 && /[^aeiouy]e$/.test(w) && !/[^aeiouy]le$/.test(w);
    var bodyLen = silentE ? w.length - 1 : w.length;
    var bodyLower = w.slice(0, bodyLen);
    if (bodyLen <= 2) return [core];
    var groups = [];
    var i = 0;
    while (i < bodyLen) {
      if (!isV(bodyLower.charAt(i))) { i++; continue; }
      var s = i;
      while (i < bodyLen && isV(bodyLower.charAt(i))) i++;
      groups.push([s, i]);
    }
    if (groups.length <= 1) return [core];
    var cuts = [];
    var digraphs = ['ch', 'sh', 'th', 'ph', 'wh', 'gh', 'ck', 'ng', 'qu'];
    for (var g = 0; g < groups.length - 1; g++) {
      var clStart = groups[g][1];
      var clEnd = groups[g + 1][0];
      var cluster = bodyLower.slice(clStart, clEnd);
      var cut;
      if (cluster.length === 0) cut = clStart;
      else if (cluster.length === 1) cut = clStart;
      else {
        var lc = cluster.toLowerCase();
        if (lc.slice(0, 2) === 'qu') cut = clStart + 2;
        else if (digraphs.indexOf(lc) >= 0 && lc !== 'ck' && lc !== 'ng') cut = clStart;
        else cut = clStart + 1;
      }
      var minCut = cuts.length ? cuts[cuts.length - 1] + 1 : 1;
      cut = clamp(cut, minCut, bodyLen - 1);
      cuts.push(cut);
    }
    var bounds = [0].concat(cuts).concat([bodyLen]);
    var chunks = [];
    for (var b = 0; b < bounds.length - 1; b++) {
      var a = bounds[b], e = bounds[b + 1];
      if (e <= a) continue;
      var piece = core.slice(a, e);
      if (b === bounds.length - 2 && silentE) piece += core.slice(bodyLen);
      if (piece) chunks.push(piece);
    }
    if (!chunks.length) return [core];
    return chunks;
  }
  function syllableText(word) {
    var chunks = syllableSplit(word);
    return chunks.join(' - ');
  }
  function cleanWord(raw) {
    var s = String(raw == null ? '' : raw).trim().replace(/^[^A-Za-z]+|[^A-Za-z]+$/g, '');
    if (!s) return '';
    if (!/^[A-Za-z][A-Za-z'-]*$/.test(s)) return '';
    if (s.length < 2 || s.length > 40) return '';
    return s;
  }
  function contextForWord(word, textEl) {
    var full = textEl ? collapse(nodePlain(textEl)) : '';
    if (!full) return word;
    var lower = full.toLowerCase(), wl = word.toLowerCase();
    var idx = lower.indexOf(wl);
    if (idx < 0) return word;
    var start = idx;
    while (start > 0 && '.!?\n'.indexOf(full.charAt(start - 1)) < 0) start--;
    var end = idx + word.length;
    while (end < full.length && '.!?\n'.indexOf(full.charAt(end)) < 0) end++;
    if (end < full.length && full.charAt(end) !== '\n') end++;
    var sentence = collapse(full.slice(start, end));
    if (sentence.length > 300) sentence = sentence.slice(0, 297) + '...';
    return sentence || word;
  }
  function closeSoundPopover() {
    if (!soundState) return;
    var ss = soundState;
    soundState = null;
    try { document.removeEventListener('keydown', ss.onKey, true); } catch (e) {}
    try { document.removeEventListener('pointerdown', ss.onOutside, true); } catch (e) {}
    try { window.removeEventListener('resize', ss.onClose); } catch (e) {}
    try { if (ss.pop && ss.pop.parentNode) ss.pop.parentNode.removeChild(ss.pop); } catch (e) {}
    try { if (ss.prevFocus && ss.prevFocus.focus && document.contains(ss.prevFocus)) ss.prevFocus.focus({ preventScroll: true }); } catch (e) {}
  }
  function openSoundPopover(word, rect, sentence, prevFocus) {
    word = cleanWord(word);
    if (!word) return;
    closeSoundPopover();
    var pop = el('div', 'zl-sound-pop');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Sound it out: ' + word);
    pop.tabIndex = -1;
    var head = el('div', 'zl-sound-head');
    head.appendChild(el('strong', 'zl-sound-word', word));
    var closeBtn = btn('Close', 'zl-acc-btn zl-sound-close', closeSoundPopover, { 'aria-label': 'Close Sound It Out' });
    head.appendChild(closeBtn);
    pop.appendChild(head);
    var chunks = syllableSplit(word);
    var sylRow = el('div', 'zl-sound-syls');
    sylRow.setAttribute('aria-label', chunks.length + ' syllable' + (chunks.length === 1 ? '' : 's') + ': ' + chunks.join(', '));
    chunks.forEach(function (ch, i) {
      if (i > 0) { var dot = el('span', 'zl-syl-dot', '.'); dot.setAttribute('aria-hidden', 'true'); sylRow.appendChild(dot); }
      sylRow.appendChild(el('span', 'zl-syl', ch));
    });
    pop.appendChild(sylRow);
    pop.appendChild(el('div', 'zl-sound-syltext', chunks.join(' - ')));
    if (sentence && sentence.toLowerCase() !== word.toLowerCase()) {
      pop.appendChild(el('p', 'zl-sound-context', 'In context: ' + sentence));
    }
    var actions = el('div', 'zl-sound-actions');
    var playBtn = btn('Play word', 'zl-acc-btn is-primary', function () {
      if (!doSpeak(word, { speed: 0.72, lang: prefs.tts_lang || 'en-us' })) zlToast('Read aloud is not available right now.');
    }, { 'aria-label': 'Play the word ' + word + ' slowly' });
    var ctxBtn = btn('Play in context', 'zl-acc-btn', function () {
      if (!doSpeak(sentence || word, { speed: 0.9, lang: prefs.tts_lang || 'en-us' })) zlToast('Read aloud is not available right now.');
    }, { 'aria-label': 'Play the word ' + word + ' in its sentence' });
    var saved = trickySaved(word);
    var saveBtn = btn(saved ? 'Saved' : 'Save tricky word', 'zl-acc-btn', function () {
      if (trickySaved(word)) { zlToast('Already saved to tricky words.'); saveBtn.textContent = 'Saved'; saveBtn.setAttribute('aria-pressed', 'true'); return; }
      saveBtn.disabled = true;
      saveTrickyWord(word).then(function (ok) {
        saveBtn.disabled = false;
        saveBtn.textContent = 'Saved';
        saveBtn.setAttribute('aria-pressed', 'true');
        zlToast(ok ? 'Saved to tricky words.' : 'Saved on this device.');
      });
    }, { 'aria-label': 'Save ' + word + ' to tricky words', pressed: saved });
    actions.append(playBtn, ctxBtn, saveBtn);
    pop.appendChild(actions);
    var status = el('p', 'zl-sound-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    pop.appendChild(status);
    document.body.appendChild(pop);
    // Position clamped inside the viewport for 390px screens.
    try {
      var vw = window.innerWidth || document.documentElement.clientWidth || 390;
      var vh = window.innerHeight || document.documentElement.clientHeight || 800;
      var w = pop.offsetWidth || 300;
      var h = pop.offsetHeight || 200;
      var left = rect ? rect.left : (vw - w) / 2;
      var top = rect ? rect.bottom + 8 : 80;
      left = clamp(left, 8, Math.max(8, vw - w - 8));
      if (top + h > vh - 8) top = rect ? Math.max(8, rect.top - h - 8) : Math.max(8, vh - h - 8);
      pop.style.left = Math.round(left) + 'px';
      pop.style.top = Math.round(top) + 'px';
    } catch (e) {}
    var ss = {
      pop: pop, prevFocus: prevFocus || document.activeElement,
      onKey: function (e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeSoundPopover(); }
      },
      onOutside: function (e) {
        if (soundState && soundState.pop && !soundState.pop.contains(e.target)) closeSoundPopover();
      },
      onClose: function () { closeSoundPopover(); }
    };
    soundState = ss;
    document.addEventListener('keydown', ss.onKey, true);
    setTimeout(function () { document.addEventListener('pointerdown', ss.onOutside, true); }, 0);
    window.addEventListener('resize', ss.onClose);
    setTimeout(function () { try { playBtn.focus({ preventScroll: true }); } catch (e) {} }, 20);
    status.textContent = chunks.length + ' syllable' + (chunks.length === 1 ? '' : 's') + '.';
  }
  function selectionInfo() {
    try {
      var sel = window.getSelection ? window.getSelection() : null;
      if (!sel || !sel.rangeCount || sel.isCollapsed) return null;
      var str = String(sel.toString() || '');
      var word = cleanWord(str);
      if (!word) return null;
      var node = sel.anchorNode;
      var elem = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
      var textEl = elem && elem.closest ? elem.closest('.ai-text') : null;
      if (!textEl || !textEl.closest('#thread')) return null;
      var rect = null;
      try { rect = sel.getRangeAt(0).getBoundingClientRect(); } catch (e) {}
      return { word: word, textEl: textEl, rect: rect };
    } catch (e) { return null; }
  }
  function maybeOpenSoundFromSelection() {
    if (soundState) return;
    var info = selectionInfo();
    if (!info) return;
    var now = Date.now();
    if (info.word.toLowerCase() === lastSoundWordAt.word && now - lastSoundWordAt.at < 600) return;
    lastSoundWordAt = { word: info.word.toLowerCase(), at: now };
    var rect = info.rect;
    if (!rect || (!rect.width && !rect.height)) {
      try { rect = info.textEl.getBoundingClientRect(); } catch (e) { rect = null; }
    }
    var prev = document.activeElement;
    openSoundPopover(info.word, rect, contextForWord(info.word, info.textEl), prev);
  }
  var trickyTrayBody = null;
  var trickyTrayModal = null;
  function fillTrickyTray(body) {
    body.textContent = '';
    body.appendChild(el('p', 'zl-acc-p', 'Words you saved to practice. Tap Hear it, say the word out loud, or use Say it where voice practice is available.'));
    if (!localTricky.length) {
      body.appendChild(el('p', 'zl-acc-empty', 'No tricky words yet. Double-click or select a word in any Zivo reply and choose Save tricky word.'));
      return;
    }
    var top = el('div', 'zl-tricky-top');
    top.appendChild(el('span', 'zl-tricky-count', localTricky.length + ' saved word' + (localTricky.length === 1 ? '' : 's')));
    top.appendChild(btn('Clear all', 'zl-acc-btn', function () {
      localTricky = [];
      updateAccessCounts();
      if (body.isConnected) fillTrickyTray(body);
      zlApi('tricky_clear', {}).then(function (res) {
        if (res && Array.isArray(res.tricky_words)) {
          localTricky = res.tricky_words.map(function (x) { return collapse(String(x || '')).toLowerCase(); }).filter(Boolean);
          updateAccessCounts(); refreshTrickyTray();
        }
      });
      zlToast('Tricky words cleared.');
    }, { 'aria-label': 'Clear all tricky words' }));
    body.appendChild(top);
    var list = el('ul', 'zl-tricky-list');
    localTricky.forEach(function (word) {
      var li = el('li', 'zl-tricky-item');
      var main = el('div', 'zl-tricky-main');
      main.appendChild(el('strong', 'zl-tricky-word', word));
      main.appendChild(el('span', 'zl-tricky-syl', syllableText(word)));
      li.appendChild(main);
      var status = el('p', 'zl-tricky-status');
      status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
      var acts = el('div', 'zl-tricky-actions');
      acts.appendChild(btn('Hear it', 'zl-acc-btn', function () {
        if (!doSpeak(word, { speed: 0.72, lang: prefs.tts_lang || 'en-us' })) zlToast('Read aloud is not available right now.');
      }, { 'aria-label': 'Hear the word ' + word }));
      var saying = false;
      var sayBtn = btn('Say it', 'zl-acc-btn', function () {
        if (saying) { if (sayBtn._rec) { try { sayBtn._rec.abort(); } catch (e) {} } saying = false; sayBtn.textContent = 'Say it'; sayBtn.setAttribute('aria-pressed', 'false'); status.textContent = 'Voice practice stopped.'; return; }
        var rec = createRecognizer();
        if (!rec) { status.textContent = 'Voice practice is not available in this browser. Tap Hear it, then say the word out loud.'; return; }
        saying = true; sayBtn.textContent = 'Stop'; sayBtn.setAttribute('aria-pressed', 'true'); sayBtn._rec = rec;
        status.textContent = 'Listening. Say ' + word + '.';
        rec.start(function (alternatives) {
          saying = false; sayBtn.textContent = 'Say it'; sayBtn.setAttribute('aria-pressed', 'false'); sayBtn._rec = null;
          var heard = alternatives.length ? alternatives[0] : '';
          var ok = pronunciationMatch(word, alternatives);
          status.textContent = ok ? ('Nice. That sounded close to ' + word + '.') : ('I heard "' + (heard || 'something soft') + '". Listen once more and try again.');
        }, function (err) {
          saying = false; sayBtn.textContent = 'Say it'; sayBtn.setAttribute('aria-pressed', 'false'); sayBtn._rec = null;
          status.textContent = recErrorMessage(err);
        });
      }, { 'aria-label': 'Practice saying the word ' + word, pressed: false });
      acts.appendChild(sayBtn);
      li.append(acts, status);
      list.appendChild(li);
    });
    body.appendChild(list);
  }
  function pronunciationMatch(word, alternatives) {
    var target = String(word || '').toLowerCase().replace(/[^a-z]/g, '');
    if (!target) return false;
    for (var i = 0; i < alternatives.length; i++) {
      var heard = String(alternatives[i] || '').toLowerCase().replace(/[^a-z]/g, '');
      if (!heard) continue;
      if (heard.indexOf(target) >= 0 || target.indexOf(heard) >= 0) return true;
      var dist = editDistance(target, heard);
      if (dist <= Math.max(1, Math.floor(target.length / 4))) return true;
    }
    return false;
  }
  function editDistance(a, b) {
    if (a === b) return 0;
    if (!a.length) return b.length;
    if (!b.length) return a.length;
    var prev = [], cur = [];
    for (var i = 0; i <= b.length; i++) prev[i] = i;
    for (var x = 1; x <= a.length; x++) {
      cur[0] = x;
      for (var y = 1; y <= b.length; y++) {
        var cost = a.charAt(x - 1) === b.charAt(y - 1) ? 0 : 1;
        cur[y] = Math.min(prev[y] + 1, cur[y - 1] + 1, prev[y - 1] + cost);
      }
      for (var k = 0; k <= b.length; k++) prev[k] = cur[k];
    }
    return prev[b.length];
  }
  function createRecognizer() {
    var SR = null;
    try { SR = window.SpeechRecognition || window.webkitSpeechRecognition || null; } catch (e) { SR = null; }
    if (!SR) return null;
    var rec = null;
    try { rec = new SR(); } catch (e) { return null; }
    function speechLang() {
      var t = String(prefs.tts_lang || 'en-us').toLowerCase();
      var map = { 'en-us': 'en-US', 'en-gb': 'en-GB', 'en-in': 'en-IN', hi: 'hi-IN', ta: 'ta-IN', te: 'te-IN', bn: 'bn-IN', mr: 'mr-IN', gu: 'gu-IN', kn: 'kn-IN', ml: 'ml-IN', pa: 'pa-IN', ur: 'ur-PK', es: 'es-ES', fr: 'fr-FR', ar: 'ar-SA' };
      return map[t] || t || 'en-US';
    }
    var handle = {
      _active: false,
      start: function (onResult, onError) {
        if (handle._active) return;
        handle._active = true;
        var ended = false;
        try { rec.lang = speechLang(); rec.interimResults = false; rec.maxAlternatives = 3; rec.continuous = false; } catch (e) {}
        rec.onresult = function (ev) {
          var list = [];
          try {
            var results = ev.results;
            for (var i = 0; i < results.length; i++) {
              var alt = results[i];
              for (var j = 0; j < alt.length; j++) {
                var t = String(alt[j].transcript || '').trim();
                if (t) list.push(t);
              }
            }
          } catch (e) {}
          ended = true;
          try { rec.stop(); } catch (e) {}
          if (typeof onResult === 'function') onResult(list);
        };
        rec.onerror = function (ev) {
          ended = true;
          var code = (ev && ev.error) ? String(ev.error) : 'error';
          if (typeof onError === 'function') onError(code);
        };
        rec.onend = function () {
          handle._active = false;
          if (!ended && typeof onError === 'function') onError('no-speech');
        };
        try { rec.start(); } catch (e) { handle._active = false; if (typeof onError === 'function') onError('start-failed'); }
      },
      stop: function () { try { rec.stop(); } catch (e) {} handle._active = false; },
      abort: function () { try { rec.abort(); } catch (e) {} handle._active = false; }
    };
    return handle;
  }
  function recErrorMessage(code) {
    code = String(code || '');
    if (code === 'not-allowed' || code === 'service-not-allowed') return 'Microphone permission is blocked. Allow the microphone or tap an answer instead.';
    if (code === 'no-speech') return 'I did not hear anything. Tap the button and try again.';
    if (code === 'audio-capture') return 'No microphone was found. You can still tap or type your answer.';
    if (code === 'network') return 'Voice input needs a connection right now. You can still tap or type.';
    if (code === 'start-failed') return 'Voice input could not start. You can still tap or type.';
    return 'Voice input stopped. You can still tap or type.';
  }
  function refreshTrickyTray() {
    if (trickyTrayBody && trickyTrayBody.isConnected) fillTrickyTray(trickyTrayBody);
  }
  function openTrickyTray() {
    closeSoundPopover();
    var m = openDialog({ title: 'Tricky words', kicker: 'Sound It Out', wide: true });
    trickyTrayModal = m;
    trickyTrayBody = m.body;
    fillTrickyTray(m.body);
    if (!localTricky.length) {
      zlApi('tricky_list', {}).then(function (res) {
        if (res && Array.isArray(res.tricky_words) && res.tricky_words.length) {
          localTricky = res.tricky_words.map(function (x) { return collapse(String(x || '')).toLowerCase(); }).filter(Boolean);
          updateAccessCounts();
          refreshTrickyTray();
        }
      });
    }
  }
  function installSoundListeners() {
    document.addEventListener('dblclick', function (e) {
      var t = e.target;
      if (!t || !t.closest) return;
      if (t.closest('.zl-sound-pop')) return;
      var textEl = t.closest('.ai-text');
      if (!textEl || !textEl.closest('#thread')) return;
      var info = selectionInfo();
      var word = info && info.word ? info.word : '';
      if (!word) {
        try {
          var sel = window.getSelection ? window.getSelection() : null;
          if (sel) {
            var raw = String(sel.toString() || '');
            var words = raw.match(/[A-Za-z][A-Za-z'-]*/g);
            if (words && words.length) word = cleanWord(words[0]);
          }
        } catch (err) {}
      }
      if (!word) return;
      var rect = (info && info.rect) || null;
      if (!rect) {
        try {
          var sel2 = window.getSelection ? window.getSelection() : null;
          if (sel2 && sel2.rangeCount) rect = sel2.getRangeAt(0).getBoundingClientRect();
        } catch (err2) {}
      }
      if (!rect || (!rect.width && !rect.height)) { try { rect = textEl.getBoundingClientRect(); } catch (err3) { rect = null; } }
      lastSoundWordAt = { word: word.toLowerCase(), at: Date.now() };
      openSoundPopover(word, rect, contextForWord(word, textEl), document.activeElement);
    });
    document.addEventListener('mouseup', function (e) {
      var t = e.target;
      if (t && t.closest && t.closest('.zl-sound-pop, .zl-acc-overlay, .zl-sound-pop button')) return;
      setTimeout(maybeOpenSoundFromSelection, 15);
    });
    document.addEventListener('touchend', function (e) {
      var t = e.target;
      if (t && t.closest && t.closest('.zl-sound-pop, .zl-acc-overlay')) return;
      setTimeout(maybeOpenSoundFromSelection, 420);
    }, { passive: true });
    document.addEventListener('scroll', function (e) {
      if (soundState && e.target && e.target !== document && !(e.target.closest && e.target.closest('.zl-sound-pop'))) closeSoundPopover();
    }, true);
    document.addEventListener('pointerdown', function (e) {
      if (soundState && e.target && !(e.target.closest && e.target.closest('.ai-text'))) closeSoundPopover();
    }, true);
  }

  /* ------------------------------------------------------------------ *
   * 8. Thread Torch
   * ------------------------------------------------------------------ */
  var torchOn = false;
  var torchBar = null;
  var torchLive = null;
  var torchFocusEl = null;
  var torchReplayBtn = null;
  var torchReplayActive = false;
  var torchReplayTimer = 0;
  var torchRowState = (typeof WeakMap === 'function') ? new WeakMap() : null;
  var torchFocusBound = false;
  function completeRows() {
    var all = Array.prototype.slice.call(document.querySelectorAll('#thread .msg.ai'));
    return all.filter(function (r) {
      if (r.hidden) return false;
      if (r.classList.contains('is-working') || r.classList.contains('streaming-answer') || r.dataset.streaming === 'true') return false;
      return !!collapse(rowVisibleText(r) || rowRawText(r));
    });
  }
  function torchAnnounce(msg) {
    if (!torchOn) return;
    try { if (typeof window.uiAnnounce === 'function' && false) window.uiAnnounce(msg); } catch (e) {}
    if (!torchLive) return;
    try {
      torchLive.textContent = '';
      setTimeout(function () { if (torchLive) torchLive.textContent = String(msg || ''); }, 30);
    } catch (e) {}
  }
  function applyTorchRow(row) {
    if (!torchOn || !row) return;
    var rows = completeRows();
    var n = rows.indexOf(row) + 1;
    if (n <= 0) return;
    if (row.dataset.zlTorchSet !== '1') {
      row.dataset.zlTorchSet = '1';
      row.setAttribute('role', 'article');
      row.tabIndex = -1;
    }
    row.setAttribute('aria-label', 'Zivo reply ' + n);
    row.setAttribute('aria-posinset', String(n));
    row.setAttribute('aria-setsize', String(rows.length));
    var tx = row.querySelector('.ai-text');
    if (tx && torchOn) tx.setAttribute('aria-live', 'off');
  }
  function markStreamingRow(row) {
    if (!row) return;
    if (row.dataset.zlTorchSet !== '1') { row.dataset.zlTorchSet = '1'; row.setAttribute('role', 'article'); }
    row.setAttribute('aria-busy', 'true');
    row.setAttribute('aria-live', 'off');
    row._zlLiveOff = true;
    var tx = row.querySelector('.ai-text');
    if (tx) tx.setAttribute('aria-live', 'off');
  }
  function scheduleTorchAnnounce(row) {
    if (!torchOn || !row || row.dataset.zlAnnounced === '1') return;
    var text = rowSpeakText(row);
    if (!text || text.length < 2) return;
    if (!torchRowState) return;
    var rs = torchRowState.get(row);
    if (!rs) { rs = {}; torchRowState.set(row, rs); }
    if (rs.text === text && rs.timer) return;
    if (rs.timer) { clearTimeout(rs.timer); rs.timer = 0; }
    rs.text = text;
    rs.timer = setTimeout(function () {
      rs.timer = 0;
      if (!torchOn || !row.isConnected) return;
      if (isBusyRow(row) || row.dataset.zlAnnounced === '1') return;
      row.dataset.zlAnnounced = '1';
      if (row._zlLiveOff) {
        try { row.removeAttribute('aria-busy'); if (row.getAttribute('aria-live') === 'off' && row._zlLiveOff) row.removeAttribute('aria-live'); } catch (e) {}
        row._zlLiveOff = false;
      }
      var rows = completeRows();
      var n = rows.indexOf(row) + 1;
      var t = rowSpeakText(row);
      var clip = t.length > 240 ? t.slice(0, 240).replace(/\s+\S*$/, '') + ' ...' : t;
      torchAnnounce('Zivo reply ' + (n > 0 ? n : rows.length + 1) + ' is ready. ' + clip);
    }, 600);
  }
  function focusTorchRow(row) {
    if (!row) return;
    if (row.tabIndex < 0 && !row.hasAttribute('tabindex')) row.tabIndex = -1;
    try { row.focus({ preventScroll: true }); } catch (e) { try { row.focus(); } catch (e2) {} }
    try { row.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' }); } catch (e) {}
    torchFocusEl = row;
    var rows = completeRows();
    var n = rows.indexOf(row) + 1;
    if (n > 0) torchAnnounce('Zivo reply ' + n + ' of ' + rows.length + '.');
  }
  function torchNextReply() {
    var rows = completeRows();
    if (!rows.length) { torchAnnounce('No complete replies yet.'); zlToast('No complete replies yet.'); return; }
    var cur = null;
    try { if (document.activeElement && document.activeElement.closest) cur = document.activeElement.closest('.msg.ai'); } catch (e) {}
    if (!cur) cur = (torchFocusEl && torchFocusEl.isConnected) ? torchFocusEl : null;
    var idx = cur ? rows.indexOf(cur) : -1;
    var next = rows[(idx + 1 + rows.length) % rows.length];
    focusTorchRow(next);
  }
  function resetTorchReplay() {
    torchReplayActive = false;
    if (torchReplayTimer) { clearTimeout(torchReplayTimer); torchReplayTimer = 0; }
    if (torchReplayBtn) {
      torchReplayBtn.setAttribute('aria-pressed', 'false');
      var lbl = torchReplayBtn.querySelector('.zl-read-label');
      if (lbl) lbl.textContent = 'Replay'; else torchReplayBtn.textContent = 'Replay';
    }
  }
  function torchReplay() {
    if (torchReplayActive) { stopSpeak(); resetTorchReplay(); torchAnnounce('Replay stopped.'); return; }
    var rows = completeRows();
    if (!rows.length) { torchAnnounce('No replies to replay yet.'); zlToast('No replies to replay yet.'); return; }
    var target = null;
    try { if (document.activeElement && document.activeElement.closest) target = document.activeElement.closest('#thread .msg.ai'); } catch (e) {}
    if (!target) target = (torchFocusEl && torchFocusEl.isConnected) ? torchFocusEl : rows[rows.length - 1];
    var text = rowSpeakText(target);
    if (!text) { torchAnnounce('That reply has no text to replay.'); return; }
    stopSpeak();
    var ok = doSpeak(text, { speed: 1 });
    if (!ok) { zlToast('Read aloud is not available right now.'); torchAnnounce('Read aloud is not available right now.'); return; }
    torchReplayActive = true;
    if (torchReplayBtn) {
      torchReplayBtn.setAttribute('aria-pressed', 'true');
      var lbl = torchReplayBtn.querySelector('.zl-read-label');
      if (lbl) lbl.textContent = 'Stop replay'; else torchReplayBtn.textContent = 'Stop replay';
    }
    var n = rows.indexOf(target) + 1;
    torchAnnounce('Replaying Zivo reply ' + (n > 0 ? n : rows.length) + '.');
    var ms = clamp(text.split(/\s+/).length / 2.4 * 1000 + 1500, 2500, 240000);
    torchReplayTimer = setTimeout(function () { if (torchReplayActive) resetTorchReplay(); }, ms);
  }
  function torchLatestQuiz() {
    var cards = document.querySelectorAll('#thread .quiz');
    if (!cards.length) { torchAnnounce('No quick check in this thread yet.'); zlToast('No quick check yet.'); return; }
    var last = cards[cards.length - 1];
    try { last.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' }); } catch (e) {}
    try {
      if (last.tabIndex === undefined || !last.hasAttribute('tabindex')) last.tabIndex = 0;
      last.focus({ preventScroll: true });
    } catch (e) {}
    last.classList.add('zl-torch-focus');
    torchFocusEl = last;
    torchAnnounce('Latest quick check.');
  }
  function torchFollowups() {
    var boxes = document.querySelectorAll('#thread .reply-followups');
    if (!boxes.length) { torchAnnounce('No follow-ups yet.'); zlToast('No follow-ups in this thread yet.'); return; }
    var last = boxes[boxes.length - 1];
    var buttons = last.querySelectorAll('button');
    if (!buttons.length) { torchAnnounce('No follow-ups for this reply.'); zlToast('No follow-ups for this reply.'); return; }
    try { last.scrollIntoView({ block: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' }); } catch (e) {}
    try { buttons[0].focus({ preventScroll: true }); } catch (e) {}
    last.classList.add('zl-torch-focus');
    torchFocusEl = last;
    torchAnnounce('Follow-ups for the latest reply.');
  }
  function openPlainText() {
    var z = ZL();
    var entries = [];
    try {
      var thread = document.getElementById('thread');
      if (thread) {
        var kids = thread.children;
        for (var i = 0; i < kids.length; i++) {
          var n = kids[i];
          if (!n.classList || !n.classList.contains('msg')) continue;
          if (n.hidden || n.classList.contains('is-working') || n.classList.contains('streaming-answer')) continue;
          if (n.classList.contains('user')) {
            var b = n.querySelector('.bubble');
            var ut = b ? collapse(nodePlain(b)) : '';
            if (ut) entries.push({ who: 'You', text: ut });
          } else if (n.classList.contains('ai')) {
            var at = rowSpeakText(n);
            if (at) entries.push({ who: 'Zivo', text: at });
          }
        }
      }
    } catch (e) {}
    var full = entries.map(function (e) { return e.who + ': ' + e.text; }).join('\n\n');
    var modal = openDialog({
      title: 'Read as plain text', kicker: 'Thread Torch', wide: true,
      onClose: function () { if (readTimers && modal && modal._btn) { var t = readTimers.get(modal._btn); if (t) { clearTimeout(t); readTimers.delete(modal._btn); } } stopSpeak(); }
    });
    var body = modal.body;
    body.textContent = '';
    body.appendChild(el('p', 'zl-acc-p', 'The whole thread as plain text. No diagrams, quizzes or formatting. Use Read aloud or Copy all.'));
    var tools = el('div', 'zl-torch-plain-tools');
    var readBtn = btn('Read aloud', 'zl-acc-btn is-primary', function () { }, { 'aria-label': 'Read the whole thread aloud', pressed: false });
    readBtn.appendChild(el('span', 'zl-read-label', 'Read aloud'));
    readBtn.addEventListener('click', function () {
      if (!full) return;
      toggleReadButton(readBtn, full, { speed: 0.95 }, 'Read aloud', 'Stop reading');
    });
    modal._btn = readBtn;
    var copyBtn = btn('Copy all', 'zl-acc-btn', function () {
      copyText(full).then(function (ok) { zlToast(ok ? 'Copied plain text.' : 'Could not copy automatically. Select the text and copy it.'); });
    }, { 'aria-label': 'Copy the whole thread as plain text' });
    tools.append(readBtn, copyBtn);
    body.appendChild(tools);
    var plain = el('div', 'zl-torch-plain');
    plain.tabIndex = 0;
    if (!entries.length) plain.appendChild(el('p', 'zl-acc-empty', 'No messages in this thread yet.'));
    else entries.forEach(function (e) {
      var blk = el('div', 'zl-torch-plain-entry');
      blk.appendChild(el('div', 'zl-torch-plain-who', e.who));
      blk.appendChild(el('p', 'zl-torch-plain-text', e.text));
      plain.appendChild(blk);
    });
    body.appendChild(plain);
    setTimeout(function () { try { readBtn.focus({ preventScroll: true }); } catch (e) {} }, 30);
  }
  function buildTorchBar() {
    var bar = el('div', 'zl-torch-bar');
    bar.id = 'zl-torch-bar';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Thread Torch navigation');
    bar.appendChild(el('span', 'zl-torch-label', 'Thread Torch'));
    var next = btn('Next reply', 'zl-acc-btn', torchNextReply, { 'aria-label': 'Go to the next Zivo reply. Shortcut Alt plus Down arrow.' });
    torchReplayBtn = btn('Replay', 'zl-acc-btn', torchReplay, { 'aria-label': 'Replay the current Zivo reply aloud. Shortcut Alt plus R.', pressed: false });
    var rb = el('span', 'zl-read-label', 'Replay');
    torchReplayBtn.textContent = '';
    torchReplayBtn.appendChild(rb);
    var quiz = btn('Latest quiz', 'zl-acc-btn', torchLatestQuiz, { 'aria-label': 'Jump to the latest quick check' });
    var fups = btn('Follow-ups', 'zl-acc-btn', torchFollowups, { 'aria-label': 'Go to the follow-ups for the latest reply' });
    var plain = btn('Read plain text', 'zl-acc-btn', openPlainText, { 'aria-label': 'Read the whole thread as plain text' });
    bar.append(next, torchReplayBtn, quiz, fups, plain);
    return bar;
  }
  function onTorchFocusIn(e) {
    if (!torchOn) return;
    var t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('#zl-torch-bar')) return;
    var row = t.closest('#thread .msg.ai');
    if (row) {
      if (torchFocusEl && torchFocusEl !== row) torchFocusEl.classList.remove('zl-torch-focus');
      row.classList.add('zl-torch-focus');
      torchFocusEl = row;
    }
  }
  function onTorchKey(e) {
    if (!torchOn) return;
    if (!e.altKey || e.ctrlKey || e.metaKey) return;
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    var k = String(e.key || '').toLowerCase();
    if (k === 'arrowdown') { e.preventDefault(); torchNextReply(); }
    else if (k === 'r') { e.preventDefault(); torchReplay(); }
  }
  function enableTorch() {
    if (torchOn) return;
    torchOn = true;
    var thread = document.getElementById('thread');
    if (thread && thread.parentNode && !document.getElementById('zl-torch-bar')) {
      torchBar = buildTorchBar();
      thread.parentNode.insertBefore(torchBar, thread);
    }
    if (!document.getElementById('zl-torch-live')) {
      torchLive = el('div', 'zl-sr-only');
      torchLive.id = 'zl-torch-live';
      torchLive.setAttribute('role', 'status');
      torchLive.setAttribute('aria-live', 'polite');
      torchLive.setAttribute('aria-atomic', 'true');
      document.body.appendChild(torchLive);
    } else torchLive = document.getElementById('zl-torch-live');
    Array.prototype.forEach.call(document.querySelectorAll('#thread .msg.ai'), function (row) {
      if (row.classList.contains('is-working') || row.classList.contains('streaming-answer')) markStreamingRow(row);
      else { applyTorchRow(row); row.dataset.zlAnnounced = '1'; }
    });
    if (!torchFocusBound) {
      torchFocusBound = true;
      document.addEventListener('focusin', onTorchFocusIn, true);
      document.addEventListener('keydown', onTorchKey);
    }
  }
  function disableTorch() {
    if (!torchOn) return;
    torchOn = false;
    resetTorchReplay();
    if (torchBar && torchBar.parentNode) torchBar.parentNode.removeChild(torchBar);
    torchBar = null; torchReplayBtn = null;
    if (torchLive && torchLive.parentNode) torchLive.parentNode.removeChild(torchLive);
    torchLive = null;
    document.removeEventListener('focusin', onTorchFocusIn, true);
    document.removeEventListener('keydown', onTorchKey);
    torchFocusBound = false;
    Array.prototype.forEach.call(document.querySelectorAll('#thread .msg.ai'), function (row) {
      row.classList.remove('zl-torch-focus');
      row.removeAttribute('aria-busy');
      var tx = row.querySelector('.ai-text');
      if (tx) tx.removeAttribute('aria-live');
      if (row.dataset.zlTorchSet === '1') {
        row.removeAttribute('role');
        row.removeAttribute('aria-label');
        row.removeAttribute('aria-posinset');
        row.removeAttribute('aria-setsize');
        row.removeAttribute('tabindex');
        row.removeAttribute('aria-live');
        delete row.dataset.zlTorchSet;
      }
      delete row.dataset.zlAnnounced;
      row._zlLiveOff = false;
    });
    Array.prototype.forEach.call(document.querySelectorAll('.zl-torch-focus'), function (n) { if (!n.classList.contains('msg')) n.classList.remove('zl-torch-focus'); });
    torchFocusEl = null;
  }
  function syncTorch() {
    if (prefs.thread_torch) enableTorch(); else disableTorch();
  }

  /* ------------------------------------------------------------------ *
   * 9. Heard That Right? + fixed visual state strip
   * ------------------------------------------------------------------ */
  var stateStrip = null;
  var stateStripLabel = '';
  function ensureStateStrip() {
    if (document.getElementById('zl-state-strip')) { stateStrip = document.getElementById('zl-state-strip'); return; }
    var strip = el('div', 'zl-state-strip');
    strip.id = 'zl-state-strip';
    strip.setAttribute('role', 'status');
    strip.setAttribute('aria-live', 'polite');
    strip.setAttribute('aria-atomic', 'true');
    strip.hidden = true;
    var shape = el('span', 'zl-state-shape');
    shape.setAttribute('aria-hidden', 'true');
    var label = el('span', 'zl-state-label');
    strip.append(shape, label);
    document.body.appendChild(strip);
    stateStrip = strip;
  }
  function updateStateStrip() {
    if (!stateStrip) ensureStateStrip();
    if (!stateStrip) return;
    var s = voiceState();
    var voiceOpen = bodyHas('voice-open');
    var callMode = !!prefs.call_mode;
    var heardOpen = !!document.getElementById('zl-heard-card');
    var visible = false, kind = 'turn', label = '';
    if (callMode) { stateStrip.hidden = true; return; }
    // This fixed pill is part of the voice workspace. In text chat the thread
    // already shows its own Thinking row, and a fixed pill here would float over
    // the last user message whenever the conversation scrolls.
    if (!voiceOpen) { stateStrip.hidden = true; return; }
    if (heardOpen) { visible = true; kind = 'turn'; label = 'Your turn: check the words'; }
    else if (s === 'listening') { visible = true; kind = 'listening'; label = 'Listening'; }
    else if (s === 'thinking') { visible = true; kind = 'thinking'; label = 'Thinking'; }
    else if (s === 'speaking') { visible = true; kind = 'speaking'; label = 'Zivo is speaking'; }
    else if (s === 'idle' && voiceOpen) { visible = true; kind = 'turn'; label = 'Your turn'; }
    if (!visible) { stateStrip.hidden = true; return; }
    stateStrip.hidden = false;
    var shape = stateStrip.querySelector('.zl-state-shape');
    if (shape) shape.className = 'zl-state-shape is-' + kind;
    var lbl = stateStrip.querySelector('.zl-state-label');
    if (lbl && label !== stateStripLabel) {
      stateStripLabel = label;
      lbl.textContent = label;
    }
  }
  var heardOpen = false;
  var heardCancelPending = null;
  function closeHeardCard() {
    var existing = document.getElementById('zl-heard-card');
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    heardOpen = false;
    updateStateStrip();
  }
  function lastUserRow() {
    var rows = document.querySelectorAll('#thread .msg.user:not(.live-msg)');
    return rows.length ? rows[rows.length - 1] : null;
  }
  function syncLastUserBubble(original, edited) {
    var row = lastUserRow();
    if (!row) return;
    var b = row.querySelector('.bubble');
    var cur = row._messageText != null ? String(row._messageText) : (b ? nodePlain(b) : '');
    if (collapse(cur) === collapse(original) || (b && collapse(nodePlain(b)) === collapse(original))) {
      row._messageText = edited;
      if (b) {
        var quotes = b.querySelector('.msg-quotes');
        if (quotes) {
          // Keep quote chips, update only the main text node if it can be isolated.
          var hadQuotes = true;
          if (hadQuotes) { b.textContent = edited; }
        } else b.textContent = edited;
      }
      try { row.dataset.messageText = edited; } catch (e) {}
    }
  }
  function removeLastUserBubble(original) {
    var row = lastUserRow();
    if (!row) return;
    var b = row.querySelector('.bubble');
    var cur = row._messageText != null ? String(row._messageText) : (b ? nodePlain(b) : '');
    if (collapse(cur) === collapse(original) || (b && collapse(nodePlain(b)) === collapse(original))) {
      if (row.parentNode) row.parentNode.removeChild(row);
    }
  }
  function heardConfirmFlow(payload, opts) {
    return new Promise(function (resolve) {
      if (heardCancelPending) {
        var prevCancel = heardCancelPending;
        heardCancelPending = null;
        try { prevCancel({ ok: false, cancelled: true, heard_retry: true }); } catch (e) {}
      }
      closeHeardCard();
      var original = String(payload.text);
      var wrap = document.querySelector('.composer-wrap');
      if (!wrap || !document.body) {
        if (origDoChat) resolve(origDoChat.call(window, payload, opts));
        else resolve({ ok: false });
        return;
      }
      var root = el('section', 'zl-heard-card');
      root.id = 'zl-heard-card';
      root.setAttribute('role', 'group');
      root.setAttribute('aria-labelledby', 'zl-heard-title');
      var head = el('div', 'zl-heard-head');
      head.appendChild(el('span', 'zl-heard-kicker', 'Voice input'));
      var h = el('h2', 'zl-heard-title', "Here's what I heard");
      h.id = 'zl-heard-title';
      head.appendChild(h);
      root.appendChild(head);
      var taId = 'zl-heard-text';
      var lab = el('label', 'zl-sr-only', 'Edit what Zivo heard');
      lab.setAttribute('for', taId);
      var ta = el('textarea', 'zl-heard-textarea');
      ta.id = taId; ta.rows = 2; ta.value = original; ta.setAttribute('autocomplete', 'off');
      root.append(lab, ta);
      var status = el('p', 'zl-heard-status');
      status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
      var actions = el('div', 'zl-heard-actions');
      var sendBtn = btn('Send', 'zl-acc-btn is-primary', null, { 'aria-label': 'Send this message' });
      var fixBtn = btn('Fix', 'zl-acc-btn', null, { 'aria-label': 'Fix the words before sending' });
      var retryBtn = btn('Try again', 'zl-acc-btn', null, { 'aria-label': 'Discard this and try speaking again' });
      actions.append(sendBtn, fixBtn, retryBtn);
      root.append(actions, status);
      var anchor = document.getElementById('composerDocs') || wrap.querySelector('.composer');
      wrap.insertBefore(root, anchor);
      heardOpen = true;
      heardCancelPending = resolve;
      updateStateStrip();
      var thinking = opts && opts.thinking;
      if (thinking && thinking.style) thinking.style.display = 'none';
      try { if (typeof window.setState === 'function') window.setState('idle'); } catch (e) {}
      function restoreThinking() { if (thinking && thinking.style) thinking.style.display = ''; }
      sendBtn.addEventListener('click', function () {
        var text = collapse(ta.value);
        if (!text) { status.textContent = 'Type or edit the words, then press Send.'; try { ta.focus(); } catch (e) {} return; }
        heardCancelPending = null;
        closeHeardCard();
        restoreThinking();
        syncLastUserBubble(original, text);
        var nextPayload = {};
        Object.keys(payload).forEach(function (k) { nextPayload[k] = payload[k]; });
        nextPayload.text = text;
        if (origDoChat) resolve(origDoChat.call(window, nextPayload, opts));
        else resolve({ ok: false });
      });
      fixBtn.addEventListener('click', function () {
        try { ta.focus(); ta.setSelectionRange(0, ta.value.length); } catch (e) {}
        status.textContent = 'Edit the words above, then press Send.';
      });
      retryBtn.addEventListener('click', function () {
        heardCancelPending = null;
        closeHeardCard();
        if (thinking) {
          try { if (typeof window.dismissThinking === 'function') window.dismissThinking(thinking); else if (thinking.parentNode) thinking.parentNode.removeChild(thinking); } catch (e) {}
        }
        removeLastUserBubble(original);
        try { if (typeof window.setState === 'function') window.setState('idle'); } catch (e) {}
        zlToast('Discarded. Try speaking again.');
        setTimeout(function () {
          try {
            if (document.body.classList.contains('voice-open') && typeof window.startRecording === 'function') window.startRecording({ fromOrb: true });
            else { var input = document.getElementById('input'); if (input) input.focus(); }
          } catch (e) {}
        }, 80);
        resolve({ ok: false, cancelled: true, heard_retry: true });
      });
      ta.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendBtn.click(); }
      });
      setTimeout(function () { try { ta.focus({ preventScroll: true }); ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) {} }, 40);
      status.textContent = 'Check the words. Send, Fix or Try again.';
    });
  }
  var origDoChat = null;
  function installDoChatWrap() {
    if (origDoChat) return true;
    if (typeof window.doChat !== 'function') return false;
    origDoChat = window.doChat;
    window.doChat = function (payload, opts) {
      if (payload && payload.voice === true && typeof payload.text === 'string' && payload.text.trim() && heardConfirmEnabled()) {
        return heardConfirmFlow(payload, opts || {});
      }
      return origDoChat.apply(this, arguments);
    };
    try { window.doChat.__zlAccessWrapped = true; } catch (e) {}
    return true;
  }

  /* ------------------------------------------------------------------ *
   * 10. Math Out Loud
   * ------------------------------------------------------------------ */
  var TEX_WORDS = {
    alpha: 'alpha', beta: 'beta', gamma: 'gamma', delta: 'delta', epsilon: 'epsilon', zeta: 'zeta', eta: 'eta',
    theta: 'theta', iota: 'iota', kappa: 'kappa', lambda: 'lambda', mu: 'mu', nu: 'nu', xi: 'xi', omicron: 'omicron',
    pi: 'pi', rho: 'rho', sigma: 'sigma', tau: 'tau', upsilon: 'upsilon', phi: 'phi', chi: 'chi', psi: 'psi', omega: 'omega',
    Gamma: 'gamma', Delta: 'delta', Theta: 'theta', Lambda: 'lambda', Pi: 'pi', Sigma: 'sigma', Phi: 'phi', Psi: 'psi', Omega: 'omega',
    le: 'less than or equal to', leq: 'less than or equal to', ge: 'greater than or equal to', geq: 'greater than or equal to',
    ne: 'not equal to', neq: 'not equal to', lt: 'less than', gt: 'greater than', approx: 'approximately equals',
    equiv: 'equivalent to', sim: 'similar to', simeq: 'approximately equal to', propto: 'proportional to',
    times: 'times', cdot: 'times', div: 'divided by', pm: 'plus or minus', mp: 'minus or plus', infty: 'infinity',
    sum: 'sum of', prod: 'product of', int: 'integral of', iint: 'double integral of', iiint: 'triple integral of', oint: 'closed integral of',
    lim: 'limit of', to: 'approaches', rightarrow: 'approaches', leftarrow: 'goes to', leftrightarrow: 'corresponds to',
    Rightarrow: 'implies', Leftarrow: 'implies', Leftrightarrow: 'if and only if', implies: 'implies', iff: 'if and only if',
    in: 'in', notin: 'not in', subset: 'is a subset of', subseteq: 'is a subset of', supset: 'is a superset of', supseteq: 'is a superset of',
    cup: 'union', cap: 'intersection', emptyset: 'empty set', forall: 'for all', exists: 'there exists',
    therefore: 'therefore', because: 'because', ldots: 'and so on', cdots: 'and so on', dots: 'and so on', vdots: 'and so on',
    partial: 'partial', nabla: 'del', angle: 'angle', perp: 'perpendicular to', parallel: 'parallel to',
    sin: 'sine', cos: 'cosine', tan: 'tangent', csc: 'cosecant', sec: 'secant', cot: 'cotangent',
    log: 'log', ln: 'natural log', exp: 'exponential of', max: 'maximum of', min: 'minimum of', gcd: 'greatest common divisor of', mod: 'modulo',
    circ: 'degrees', degree: 'degrees', prime: 'prime', in: 'in', hbar: 'h bar', ell: 'ell', Re: 'real part', Im: 'imaginary part', aleph: 'aleph',
    langle: 'left angle bracket', rangle: 'right angle bracket', lvert: 'absolute value of', rvert: 'absolute value', mid: 'given',
    lceil: 'ceiling of', rceil: 'end ceiling', lfloor: 'floor of', rfloor: 'end floor'
  };
  function readTexArg(s, i) {
    while (i < s.length && /\s/.test(s.charAt(i))) i++;
    if (i >= s.length) return { text: '', end: i };
    if (s.charAt(i) === '{') {
      var depth = 0, start = i + 1, j = i;
      for (; j < s.length; j++) {
        var ch = s.charAt(j);
        if (ch === '{' && s.charAt(j - 1) !== '\\') depth++;
        else if (ch === '}' && s.charAt(j - 1) !== '\\') { depth--; if (depth === 0) break; }
      }
      return { text: s.slice(start, j), end: Math.min(s.length, j + 1) };
    }
    if (s.charAt(i) === '\\') {
      var m = s.slice(i + 1).match(/^[A-Za-z]+/);
      if (m) return { text: s.substr(i, m[0].length + 1), end: i + m[0].length + 1 };
      return { text: s.substr(i, 2), end: i + 2 };
    }
    return { text: s.charAt(i), end: i + 1 };
  }
  function texWords(s, depth) {
    s = String(s || '');
    depth = depth || 0;
    if (depth > 8) return '';
    var out = '';
    var i = 0;
    while (i < s.length) {
      var c = s.charAt(i);
      if (c === '\\') {
        var m = s.slice(i + 1).match(/^[A-Za-z]+/);
        var cmd = m ? m[0] : '';
        if (cmd) {
          i += 1 + cmd.length;
          if (cmd === 'frac' || cmd === 'dfrac' || cmd === 'tfrac') {
            var a = readTexArg(s, i); i = a.end;
            var b = readTexArg(s, i); i = b.end;
            var an = texWords(a.text, depth + 1).trim(), bn = texWords(b.text, depth + 1).trim();
            var aw = /\s/.test(an) ? '(' + an + ')' : an;
            var bw = /\s/.test(bn) ? '(' + bn + ')' : bn;
            out += ' ' + (aw || '0') + ' over ' + (bw || '0') + ' ';
            continue;
          }
          if (cmd === 'sqrt') {
            while (i < s.length && /\s/.test(s.charAt(i))) i++;
            var idx = null;
            if (s.charAt(i) === '[') {
              var close = s.indexOf(']', i);
              if (close > i) { idx = s.slice(i + 1, close); i = close + 1; }
            }
            var arg = readTexArg(s, i); i = arg.end;
            var val = texWords(arg.text, depth + 1).trim();
            var wrapped = /\s/.test(val) ? '(' + val + ')' : val;
            var prefix = idx === '3' ? 'cube root of ' : (idx ? texWords(idx, depth + 1).trim() + 'th root of ' : 'square root of ');
            out += ' ' + prefix + (wrapped || 'x') + ' ';
            continue;
          }
          if (cmd === 'text' || cmd === 'mathrm' || cmd === 'mathbf' || cmd === 'mathit' || cmd === 'operatorname' || cmd === 'textbf' || cmd === 'mbox' || cmd === 'rm' || cmd === 'it') {
            var g = readTexArg(s, i); i = g.end;
            out += ' ' + texWords(g.text, depth + 1) + ' ';
            continue;
          }
          if (cmd === 'overline' || cmd === 'bar') {
            var gb = readTexArg(s, i); i = gb.end;
            out += ' ' + texWords(gb.text, depth + 1) + ' bar ';
            continue;
          }
          if (cmd === 'vec' || cmd === 'hat') {
            var gv = readTexArg(s, i); i = gv.end;
            out += ' ' + (cmd === 'vec' ? 'vector ' : 'hat ') + texWords(gv.text, depth + 1) + ' ';
            continue;
          }
          if (cmd === 'left' || cmd === 'right' || cmd === 'big' || cmd === 'Big' || cmd === 'bigg' || cmd === 'Bigg') {
            while (i < s.length && /\s/.test(s.charAt(i))) i++;
            if (s.charAt(i) === '\\') {
              var dm = s.slice(i + 1).match(/^[A-Za-z]+/);
              if (dm) { i += 1 + dm[0].length; continue; }
            }
            if (s.charAt(i) === '.') { i++; continue; }
            continue;
          }
          if (cmd === 'quad' || cmd === 'qquad' || cmd === 'hspace' || cmd === 'vspace' || cmd === 'displaystyle' || cmd === 'textstyle' || cmd === 'limits' || cmd === 'nolimits') {
            if (cmd === 'hspace' || cmd === 'vspace') { var sk = readTexArg(s, i); i = sk.end; }
            out += ' ';
            continue;
          }
          if (cmd === 'begin' || cmd === 'end' || cmd === 'color') {
            var env = readTexArg(s, i); i = env.end;
            out += ' ';
            continue;
          }
          if (TEX_WORDS[cmd]) { out += ' ' + TEX_WORDS[cmd] + ' '; continue; }
          out += ' ' + cmd.replace(/([a-z])([A-Z])/g, '$1 $2') + ' ';
          continue;
        }
        var sym = s.charAt(i + 1) || '';
        i += 2;
        if (sym === ',' || sym === ';' || sym === ':' || sym === '!' || sym === ' ' || sym === '\\') { out += ' '; continue; }
        if (sym === '%') { out += ' percent '; continue; }
        if (sym === '$' || sym === '#' || sym === '_' || sym === '{' || sym === '}' || sym === '|') { out += ' ' + sym + ' '; continue; }
        if (sym === '&') { out += ' and '; continue; }
        out += ' ' + sym + ' ';
        continue;
      }
      if (c === '^' || c === '_') {
        var arg2 = readTexArg(s, i + 1); i = arg2.end;
        var aw2 = texWords(arg2.text, depth + 1).trim();
        if (c === '^') {
          if (aw2 === '2') out += ' squared ';
          else if (aw2 === '3') out += ' cubed ';
          else if (!aw2) out += ' ';
          else if (aw2.length <= 2 || /^[0-9]+$/.test(aw2)) out += ' to the power ' + aw2 + ' ';
          else out += ' to the power of (' + aw2 + ') ';
        } else {
          out += aw2 ? (aw2.length <= 2 ? ' sub ' + aw2 + ' ' : ' sub (' + aw2 + ') ') : ' ';
        }
        continue;
      }
      if (c === '{' || c === '}') { i++; out += ' '; continue; }
      if (c === '(') { out += ' ( '; i++; continue; }
      if (c === ')') { out += ' ) '; i++; continue; }
      if (c === '+') { out += ' plus '; i++; continue; }
      if (c === '=') { out += ' equals '; i++; continue; }
      if (c === '<') { out += ' is less than '; i++; continue; }
      if (c === '>') { out += ' is greater than '; i++; continue; }
      if (c === '/') { out += ' divided by '; i++; continue; }
      if (c === '*') { out += ' times '; i++; continue; }
      if (c === '-') {
        var prev = out.replace(/\s+$/, '');
        var unary = !prev || /(?:plus|minus|equals|times|divided by|over|to the power|negative)$/.test(prev) || /\($/.test(prev);
        out += unary ? ' negative ' : ' minus ';
        i++;
        continue;
      }
      if (c === ',') { out += ' comma '; i++; continue; }
      if (c === '&') { out += ' and '; i++; continue; }
      if (c === '~' || c === ' ' || c === '\t' || c === '\n' || c === '\r') { out += ' '; i++; continue; }
      if (/[A-Za-z0-9]/.test(c)) {
        var tok = null;
        if (/[0-9]/.test(c)) tok = s.slice(i).match(/^[0-9]+(?:\.[0-9]+)?/);
        else tok = s.slice(i).match(/^[A-Za-z]+/);
        if (tok) { out += tok[0] + ' '; i += tok[0].length; continue; }
      }
      out += ' ' + c + ' ';
      i++;
    }
    return out.replace(/\s+/g, ' ').trim();
  }
  function texToWords(tex) {
    var s = String(tex == null ? '' : tex).trim();
    if (!s) return '';
    s = s.replace(/^\$+|\$+$/g, '').replace(/^\\\(|\\\)$/g, '').replace(/^\\\[|\\\]$/g, '');
    s = s.replace(/\\(?:label|tag)\{[^{}]*\}/g, '').replace(/\\nonumber\b/g, '');
    var out = texWords(s, 0);
    out = out.replace(/\(\s*\)/g, ' ').replace(/\s+/g, ' ').trim();
    return out;
  }
  function dotsCell(dots) {
    var bits = 0;
    for (var i = 0; i < dots.length; i++) {
      var d = Number(dots.charAt(i));
      if (d >= 1 && d <= 6) bits |= (1 << (d - 1));
    }
    return String.fromCharCode(0x2800 + bits);
  }
  var BRAILLE_LETTER_DOTS = {
    a: '1', b: '12', c: '14', d: '145', e: '15', f: '124', g: '1245', h: '125', i: '24', j: '245',
    k: '13', l: '123', m: '134', n: '1345', o: '135', p: '1234', q: '12345', r: '1235', s: '234', t: '2345',
    u: '136', v: '1236', w: '2456', x: '1346', y: '13456', z: '1356'
  };
  var NUM_IND = dotsCell('3456');
  var G1_IND = dotsCell('56');
  function nemethCell(ch) {
    var c = String(ch);
    if (c >= '0' && c <= '9') {
      var idx = c === '0' ? 9 : (Number(c) - 1);
      var letter = 'abcdefghij'[idx];
      return NUM_IND + dotsCell(BRAILLE_LETTER_DOTS[letter]);
    }
    if (/[A-Za-z]/.test(c)) {
      var low = c.toLowerCase();
      var upper = c !== low;
      return G1_IND + (upper ? dotsCell('6') : '') + dotsCell(BRAILLE_LETTER_DOTS[low] || '1');
    }
    if (c === '+') return dotsCell('346');
    if (c === '-') return dotsCell('36');
    if (c === '=') return dotsCell('46') + dotsCell('13');
    if (c === '*') return dotsCell('236');
    if (c === '/') return dotsCell('34') + dotsCell('14');
    if (c === '^') return dotsCell('45');
    if (c === '_') return dotsCell('26');
    if (c === '(') return dotsCell('56') + dotsCell('23');
    if (c === ')') return dotsCell('56') + dotsCell('23');
    if (c === '.') return dotsCell('46');
    if (c === ',') return dotsCell('6');
    if (c === '<') return dotsCell('56') + dotsCell('46') + dotsCell('13');
    if (c === '>') return dotsCell('56') + dotsCell('46') + dotsCell('13');
    if (c === ' ') return ' ';
    return G1_IND + dotsCell('6');
  }
  function texToNemeth(tex) {
    var s = String(tex == null ? '' : tex).trim();
    if (!s) return '';
    s = s.replace(/^\$+|\$+$/g, '').replace(/^\\\(|\\\)$/g, '').replace(/^\\\[|\\\]$/g, '');
    for (var k = 0; k < 6; k++) {
      var next = s.replace(/\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}/g, '($1)/($2)');
      if (next === s) break;
      s = next;
    }
    s = s.replace(/\\sqrt\{([^{}]*)\}/g, 'root($1)');
    s = s.replace(/\\(?:left|right|displaystyle|textstyle|limits|nolimits)\b/g, ' ');
    s = s.replace(/\\(?:text|mathrm|mathbf|mathit|operatorname|mbox)\{([^{}]*)\}/g, '$1');
    s = s.replace(/\\[,;:!]/g, ' ').replace(/\\quad\b|\\qquad\b/g, ' ');
    var CMD_MAP = { times: '*', cdot: '*', div: '/', pm: '+/-', mp: '-/+', le: '<=', leq: '<=', ge: '>=', geq: '>=', ne: '!=', neq: '!=', approx: '~', sim: '~', equiv: '=', to: '->', rightarrow: '->', leftarrow: '<-', Rightarrow: '=>', implies: '=>', infty: 'inf', pi: 'pi', theta: 'theta', alpha: 'alpha', beta: 'beta', gamma: 'gamma', delta: 'delta', lambda: 'lambda', mu: 'mu', sigma: 'sigma', omega: 'omega', sum: 'sum', prod: 'prod', int: 'int', in: 'in', subset: 'subset', cup: 'cup', cap: 'cap' };
    s = s.replace(/\\([A-Za-z]+)/g, function (m, name) { return ' ' + (CMD_MAP[name] || name) + ' '; });
    s = s.replace(/[{}]/g, '');
    s = s.replace(/\^\{([^{}]*)\}/g, '^$1').replace(/_\{([^{}]*)\}/g, '_$1');
    var out = '';
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      if (ch === '^' || ch === '_') {
        out += ch === '^' ? dotsCell('45') : dotsCell('26');
        var rest = s.slice(i + 1).match(/^([0-9]+|[A-Za-z]|[^A-Za-z0-9])/);
        if (rest) {
          var atom = rest[1];
          if (/^[0-9]+$/.test(atom)) {
            for (var d = 0; d < atom.length; d++) out += nemethCell(atom.charAt(d));
          } else out += nemethCell(atom);
          i += rest[1].length;
        }
        continue;
      }
      out += nemethCell(ch);
    }
    return out;
  }
  function enhanceMath(row) {
    if (!row || !row.querySelector) return;
    var sel = '.zivo-math, .zivo-math-fallback, .katex-display, .katex, .math, [data-tex], math';
    var nodes;
    try { nodes = Array.prototype.slice.call(row.querySelectorAll(sel)); } catch (e) { return; }
    var chosen = nodes.filter(function (n) {
      if (n.dataset && n.dataset.zlMathDone === '1') return false;
      if (n.closest && n.closest('.zl-math-tools')) return false;
      if (n.closest && n.closest('.zl-st-block, .zl-tl-block, .zl-focus-card, .zl-fair-panel, .zl-torch-bar, .zl-math-tools')) return false;
      var par = n.parentElement;
      while (par && par !== row) {
        if (nodes.indexOf(par) >= 0) return false;
        par = par.parentElement;
      }
      return true;
    });
    chosen.forEach(function (node) {
      try { addMathTools(row, node); } catch (e) {}
    });
  }
  function addMathTools(row, node) {
    if (!node || (node.dataset && node.dataset.zlMathDone === '1')) return;
    node.dataset.zlMathDone = '1';
    var tex = '';
    if (node.getAttribute && node.getAttribute('data-tex')) tex = node.getAttribute('data-tex');
    if (!tex && node.querySelector) {
      var ann = node.querySelector('annotation[encoding="application/x-tex"]');
      if (ann) tex = ann.textContent || '';
    }
    if (!tex && node.getAttribute) tex = node.getAttribute('data-plain') || '';
    if (!tex) tex = node.textContent || '';
    tex = collapse(tex);
    var spoken = texToWords(tex) || collapse(node.getAttribute && node.getAttribute('aria-label')) || collapse(node.textContent);
    if (!spoken) return;
    if (!node.querySelector || (!node.querySelector('.katex-mathml') && !node.querySelector('math'))) {
      try { if (!node.getAttribute('aria-label')) node.setAttribute('aria-label', 'Equation: ' + spoken); } catch (e) {}
    }
    var tools = el('span', 'zl-math-tools');
    tools.setAttribute('role', 'group');
    tools.setAttribute('aria-label', 'Math tools for: ' + spoken);
    var hear = btn('Hear', 'zl-acc-btn zl-math-btn', function () {
      if (hear.getAttribute('aria-pressed') === 'true') { stopSpeak(); hear.setAttribute('aria-pressed', 'false'); return; }
      stopSpeak();
      if (!doSpeak(spoken, { speed: 0.95 })) { zlToast('Read aloud is not available right now.'); return; }
      hear.setAttribute('aria-pressed', 'true');
      setTimeout(function () { if (hear.isConnected) hear.setAttribute('aria-pressed', 'false'); }, clamp(spoken.split(/\s+/).length / 2.3 * 1000 + 1500, 2000, 90000));
    }, { 'aria-label': 'Speak equation: ' + spoken, title: 'Speak equation', pressed: false });
    var stepsBtn = btn('Steps', 'zl-acc-btn zl-math-btn', function () { openMathSteps(row, tex, spoken); }, { 'aria-label': 'Explore steps for this equation', title: 'Step explore' });
    var nemBtn = btn('Nemeth', 'zl-acc-btn zl-math-btn', function () { copyNemeth(tex, spoken); }, { 'aria-label': 'Copy equation as Nemeth: ' + spoken, title: 'Copy as Nemeth' });
    tools.append(hear, stepsBtn, nemBtn);
    if (node.parentNode) node.parentNode.insertBefore(tools, node.nextSibling);
  }
  function genericMathSteps(tex, spoken) {
    var steps = [];
    var eq = '';
    var depth = 0;
    for (var i = 0; i < tex.length; i++) {
      var ch = tex.charAt(i);
      if (ch === '{') depth++;
      else if (ch === '}') depth = Math.max(0, depth - 1);
      else if (ch === '=' && depth === 0) { eq = tex.slice(i + 1); break; }
    }
    if (eq) {
      var left = '';
      depth = 0;
      for (var j = 0; j < tex.length; j++) {
        var c2 = tex.charAt(j);
        if (c2 === '{') depth++;
        else if (c2 === '}') depth = Math.max(0, depth - 1);
        else if (c2 === '=' && depth === 0) break;
        left += c2;
      }
      steps.push({ step: 'Read the whole equation out loud: ' + spoken + '.', why: 'Saying it in words makes the symbols easier to hold in mind.' });
      steps.push({ step: 'Look at the left side: ' + (texToWords(left) || 'the left side') + '.', why: 'Name what the left side is doing before you change anything.' });
      steps.push({ step: 'Look at the right side: ' + (texToWords(eq) || 'the right side') + '.', why: 'Name what the right side is doing.' });
      steps.push({ step: 'Both sides balance. Whatever you do to one side, do the same to the other.', why: 'An equation is a balance scale.' });
      steps.push({ step: 'Pick a simple value for the variable, say both sides out loud, and check if they match.', why: 'Testing a value turns symbols into something concrete.' });
    } else {
      steps.push({ step: 'Read the expression out loud: ' + spoken + '.', why: 'Hearing it once gives your brain a second route in.' });
      steps.push({ step: 'Point to each symbol and name it: numbers, letters, and signs.', why: 'Naming each part reduces visual clutter.' });
      steps.push({ step: 'Say the order of operations in words: brackets, powers, times and divide, plus and minus.', why: 'Order of operations tells you which part to handle first.' });
      steps.push({ step: 'Try it with one easy number in place of each letter and say the result.', why: 'A quick test shows how the expression behaves.' });
    }
    return steps;
  }
  function lessonMathSteps(row) {
    var lesson = rowLesson(row, {});
    if (!lesson) return [];
    var raw = lesson.math_steps;
    if (!Array.isArray(raw) || !raw.length) return [];
    var out = [];
    raw.forEach(function (it) {
      if (it == null) return;
      if (typeof it === 'string') { if (it.trim()) out.push({ step: it.trim(), why: '' }); return; }
      if (typeof it === 'object') {
        var s = collapse(String(it.step || it.text || it.label || it.line || ''));
        var w = collapse(String(it.why || it.detail || it.note || it.reason || ''));
        if (s) out.push({ step: s, why: w });
      }
    });
    return out.slice(0, 12);
  }
  function openMathSteps(row, tex, spoken) {
    var steps = lessonMathSteps(row);
    if (!steps.length) steps = genericMathSteps(tex, spoken);
    if (!steps.length) { zlToast('No steps for this equation yet.'); return; }
    var modal = openDialog({ title: 'Math out loud', kicker: 'Step explore', wide: true });
    var body = modal.body;
    body.textContent = '';
    body.appendChild(el('p', 'zl-acc-p', 'Take the equation one step at a time. Each step can be read aloud.'));
    var idx = 0;
    var counter = el('div', 'zl-math-step-count');
    var stepEl = el('p', 'zl-math-step-text');
    stepEl.tabIndex = 0;
    var whyEl = el('p', 'zl-math-step-why');
    var live = el('div', 'zl-math-step-live');
    live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite');
    var controls = el('div', 'zl-acc-actions');
    var back = btn('Back', 'zl-acc-btn', function () { show(idx - 1); }, { 'aria-label': 'Previous math step' });
    var hear = btn('Hear this step', 'zl-acc-btn', function () {
      toggleReadButton(hear, steps[idx].step + (steps[idx].why ? '. ' + steps[idx].why : ''), { speed: 0.95 }, 'Hear this step', 'Stop reading');
    }, { 'aria-label': 'Hear this step aloud', pressed: false });
    hear.textContent = '';
    hear.appendChild(el('span', 'zl-read-label', 'Hear this step'));
    var next = btn('Next', 'zl-acc-btn is-primary', function () { show(idx + 1); }, { 'aria-label': 'Next math step' });
    controls.append(back, hear, next);
    body.append(counter, stepEl, whyEl, live, controls);
    function show(n) {
      idx = clamp(n, 0, steps.length - 1);
      counter.textContent = 'Step ' + (idx + 1) + ' of ' + steps.length;
      stepEl.textContent = steps[idx].step;
      whyEl.textContent = steps[idx].why ? ('Why: ' + steps[idx].why) : '';
      whyEl.hidden = !steps[idx].why;
      back.disabled = idx <= 0;
      next.disabled = idx >= steps.length - 1;
      try { live.textContent = ''; setTimeout(function () { if (live.isConnected) live.textContent = 'Step ' + (idx + 1) + ' of ' + steps.length + '. ' + steps[idx].step; }, 30); } catch (e) {}
    }
    show(0);
    setTimeout(function () { try { stepEl.focus({ preventScroll: true }); } catch (e) {} }, 30);
  }
  function copyNemeth(tex, spoken) {
    var nem = texToNemeth(tex);
    if (!nem) { zlToast('Nothing to copy for this equation.'); return; }
    copyText(nem).then(function (ok) {
      if (ok) {
        zlToast('Copied as Nemeth (simple map).');
        return;
      }
      var m = openDialog({ title: 'Copy as Nemeth', kicker: 'Math out loud' });
      var b = m.body;
      b.textContent = '';
      b.appendChild(el('p', 'zl-acc-p', 'Automatic copy was blocked. Here is the simple Nemeth-style braille map for this equation (grades 1-2: digits, letters and common symbols). Select it and copy.'));
      var pre = el('pre', 'zl-nemeth-pre', nem);
      pre.tabIndex = 0;
      b.appendChild(pre);
      if (spoken) b.appendChild(el('p', 'zl-acc-note', 'Spoken version: ' + spoken));
      var row = el('div', 'zl-acc-actions');
      row.appendChild(btn('Try copy again', 'zl-acc-btn is-primary', function () {
        copyText(nem).then(function (ok2) { zlToast(ok2 ? 'Copied as Nemeth (simple map).' : 'Copy is still blocked. Select the text above.'); });
      }, { 'aria-label': 'Try copying the Nemeth text again' }));
      row.appendChild(btn('Close', 'zl-acc-btn', function () { m.close(); }, { 'aria-label': 'Close Nemeth dialog' }));
      b.appendChild(row);
    });
  }

  /* ------------------------------------------------------------------ *
   * 11. Fair Check (wrap buildQuiz + enhance existing cards)
   * ------------------------------------------------------------------ */
  var QUIZ_LETTERS = ['A', 'B', 'C', 'D'];
  var quizWrapped = false;
  function installQuizWrap() {
    if (quizWrapped) return true;
    if (typeof window.buildQuiz !== 'function') return false;
    var origBuildQuiz = window.buildQuiz;
    window.buildQuiz = function (quiz, opts) {
      var card = origBuildQuiz.apply(this, arguments);
      if (card) { try { enhanceQuizCard(card, quiz); } catch (e) {} }
      return card;
    };
    try { window.buildQuiz.__zlAccessWrapped = true; } catch (e) {}
    quizWrapped = true;
    return true;
  }
  function quizAnswerIndex(card, quizData) {
    if (quizData && typeof quizData.answer === 'number' && quizData.answer >= 0 && quizData.answer <= 3) return quizData.answer;
    var btns = card.querySelectorAll('.quiz-option');
    for (var i = 0; i < btns.length; i++) if (btns[i].classList.contains('correct')) return i;
    return -1;
  }
  function quizSpeechToIndex(alternatives, options, eliminated) {
    function alive(i) { return eliminated.indexOf(i) < 0; }
    for (var a = 0; a < alternatives.length; a++) {
      var raw = String(alternatives[a] || '').toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
      if (!raw) continue;
      var words = raw.split(' ');
      var letter = -1;
      var m = raw.match(/\b(?:option|answer|choice|letter)\s+([abcd])\b/);
      if (m) letter = 'abcd'.indexOf(m[1]);
      if (letter < 0 && words.length <= 3 && /^[abcd]$/.test(words[0])) letter = 'abcd'.indexOf(words[0]);
      if (letter < 0 && /^[abcd]$/.test(raw)) letter = 'abcd'.indexOf(raw);
      if (letter >= 0) {
        if (!alive(letter)) return -2;
        return letter;
      }
      var num = -1;
      var nm = raw.match(/\b(?:option|number|choice|answer)\s+([1-4])\b/);
      if (nm) num = Number(nm[1]) - 1;
      if (num < 0) {
        if (/\b(first|one|1st)\b/.test(raw)) num = 0;
        else if (/\b(second|two|2nd)\b/.test(raw)) num = 1;
        else if (/\b(third|three|3rd)\b/.test(raw)) num = 2;
        else if (/\b(fourth|four|4th)\b/.test(raw)) num = 3;
      }
      if (num >= 0) {
        if (!alive(num)) return -2;
        return num;
      }
      var best = -1, bestScore = 0;
      for (var i = 0; i < options.length; i++) {
        if (!alive(i)) continue;
        var opt = String(options[i] || '').toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
        if (!opt) continue;
        var score = 0;
        if (raw.indexOf(opt) >= 0 && opt.length > 1) score += 10;
        var ow = opt.split(' ').filter(function (w) { return w.length > 1 || /[0-9]/.test(w); });
        var hit = 0, total = 0;
        ow.forEach(function (w) {
          total++;
          if (words.indexOf(w) >= 0) hit++;
        });
        if (total) {
          if (hit === total) score += 6;
          score += hit;
        }
        if (score > bestScore) { bestScore = score; best = i; }
      }
      if (best >= 0 && bestScore >= 1) return best;
    }
    return -1;
  }
  function enhanceQuizCard(card, quizData) {
    if (!card || card.dataset.zlFairDone === '1') return;
    card.dataset.zlFairDone = '1';
    var qEl = card.querySelector('.quiz-question');
    var optBtns = Array.prototype.slice.call(card.querySelectorAll('.quiz-option'));
    if (!qEl || optBtns.length !== 4) return;
    var question = collapse(qEl.textContent || '');
    var options = [];
    var qOpts = (quizData && Array.isArray(quizData.options)) ? quizData.options : [];
    optBtns.forEach(function (b, i) {
      var t = b.querySelector('.quiz-option-text');
      var txt = collapse(t ? (t.textContent || '') : (b.textContent || ''));
      options.push(txt || collapse(qOpts[i] || ''));
    });
    var answerIdx = quizAnswerIndex(card, quizData);
    var st = { eliminated: [], rec: null, recognizing: false, answerIdx: answerIdx, options: options, eliminatedBefore: -1, readOn: false };
    card._zlFair = st;
    var panelId = uid('zl-fair-panel');
    var top = el('div', 'zl-fair-top');
    var showBtn = btn('Show what I know', 'zl-acc-btn zl-fair-toggle', null, { 'aria-expanded': 'false', 'aria-controls': panelId, 'aria-label': 'Show what I know: read aloud, voice answer and narrowing tools' });
    showBtn.appendChild(el('span', 'zl-read-label', 'Show what I know'));
    var chip = el('span', 'zl-fair-chip', 'Untimed');
    top.append(showBtn, chip);
    card.insertBefore(top, qEl.nextSibling);
    var panel = el('div', 'zl-fair-panel');
    panel.id = panelId;
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', 'Fair Check tools');
    panel.hidden = true;
    var note = el('p', 'zl-fair-note');
    panel.appendChild(note);
    var row1 = el('div', 'zl-fair-row');
    var readBtn = btn('Read question and choices', 'zl-acc-btn', null, { 'aria-label': 'Read the question and all choices aloud', pressed: false });
    readBtn.textContent = '';
    readBtn.appendChild(el('span', 'zl-read-label', 'Read question and choices'));
    row1.appendChild(readBtn);
    panel.appendChild(row1);
    var optRow = el('div', 'zl-fair-opt-row');
    var replayBtns = [];
    options.forEach(function (opt, i) {
      var rb = btn('Hear ' + QUIZ_LETTERS[i], 'zl-acc-btn zl-fair-opt', function () {
        stopReading();
        if (!doSpeak('Option ' + QUIZ_LETTERS[i] + '. ' + options[i], { speed: 0.95 })) zlToast('Read aloud is not available right now.');
      }, { 'aria-label': 'Replay option ' + QUIZ_LETTERS[i] + ': ' + options[i] });
      replayBtns.push(rb);
      optRow.appendChild(rb);
    });
    panel.appendChild(optRow);
    var row2 = el('div', 'zl-fair-row');
    var voiceBtn = btn('Answer by voice', 'zl-acc-btn', null, { 'aria-label': 'Answer this quiz by voice', pressed: false });
    voiceBtn.textContent = '';
    voiceBtn.appendChild(el('span', 'zl-read-label', 'Answer by voice'));
    var narrowBtn = btn('Narrow to two choices', 'zl-acc-btn', null, { 'aria-label': 'Narrow to two choices by removing two wrong options' });
    var allBtn = btn('Show all choices', 'zl-acc-btn', null, { 'aria-label': 'Show all four choices again' });
    allBtn.hidden = true;
    var retryBtn = btn('Retry', 'zl-acc-btn', null, { 'aria-label': 'Retry with a new similar quick check' });
    row2.append(voiceBtn, narrowBtn, allBtn, retryBtn);
    panel.appendChild(row2);
    var status = el('p', 'zl-fair-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    panel.appendChild(status);
    card.insertBefore(panel, top.nextSibling);

    function answered() { return card.dataset.answered === 'true'; }
    function setStatus(msg) { try { status.textContent = ''; setTimeout(function () { if (status.isConnected) status.textContent = String(msg || ''); }, 20); } catch (e) {} }
    function fullReadText() {
      return 'Question. ' + question + '. ' + options.map(function (o, i) { return 'Option ' + QUIZ_LETTERS[i] + '. ' + o + '.'; }).join(' ');
    }
    function stopReading() {
      if (readBtn.getAttribute('aria-pressed') === 'true') toggleReadButton(readBtn, fullReadText(), { speed: 0.95 }, 'Read question and choices', 'Stop reading');
    }
    function openPanel(open) {
      panel.hidden = !open;
      showBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      var lbl = showBtn.querySelector('.zl-read-label');
      if (lbl) lbl.textContent = open ? 'Hide what I know' : 'Show what I know';
    }
    showBtn.addEventListener('click', function () {
      var willOpen = panel.hidden;
      if (!willOpen) stopReading();
      openPanel(willOpen);
    });
    readBtn.addEventListener('click', function () {
      toggleReadButton(readBtn, fullReadText(), { speed: 0.95 }, 'Read question and choices', 'Stop reading');
    });
    function narrow() {
      if (answered()) { setStatus('This check is already answered.'); return; }
      if (answerIdx < 0) { setStatus('Narrowing is not available for this check.'); return; }
      if (st.eliminated.length) return;
      var keepWrong = (answerIdx + 1) % 4;
      for (var i = 0; i < 4; i++) {
        if (i === answerIdx || i === keepWrong) continue;
        var b = optBtns[i];
        st.eliminated.push(i);
        b.hidden = true; b.disabled = true; b.tabIndex = -1; b.setAttribute('aria-hidden', 'true');
        if (replayBtns[i]) replayBtns[i].disabled = true;
      }
      card.classList.add('zl-fair-narrowed');
      narrowBtn.disabled = true;
      allBtn.hidden = false;
      setStatus('Two wrong choices removed. Two choices remain.');
    }
    narrowBtn.addEventListener('click', narrow);
    allBtn.addEventListener('click', function () {
      if (answered()) { setStatus('This check is already answered.'); return; }
      showAll();
    });
    function showAll() {
      st.eliminated.forEach(function (i) {
        var b = optBtns[i];
        b.hidden = false; b.disabled = false; b.removeAttribute('aria-hidden'); b.removeAttribute('tabindex');
        if (replayBtns[i]) replayBtns[i].disabled = false;
      });
      st.eliminated = [];
      card.classList.remove('zl-fair-narrowed');
      narrowBtn.disabled = (answerIdx < 0);
      allBtn.hidden = true;
      setStatus('All four choices are back.');
    }
    if (answerIdx < 0) {
      narrowBtn.disabled = true;
      narrowBtn.title = 'Narrowing is not available for this check.';
    }
    function resetVoiceBtn() {
      st.recognizing = false; st.rec = null;
      voiceBtn.setAttribute('aria-pressed', 'false');
      var l = voiceBtn.querySelector('.zl-read-label'); if (l) l.textContent = 'Answer by voice';
    }
    function onVoiceResult(alts) {
      resetVoiceBtn();
      var txt = alts && alts.length ? alts[0] : '';
      var idx = quizSpeechToIndex(alts || [], options, st.eliminated);
      if (idx === -2) { setStatus('That choice was removed when the quiz narrowed. Pick one of the two choices left.'); return; }
      if (idx >= 0 && idx <= 3) {
        if (optBtns[idx].hidden || optBtns[idx].disabled) { setStatus('That choice is not available. Pick one of the choices shown.'); return; }
        setStatus('Heard "' + txt + '". Selected ' + QUIZ_LETTERS[idx] + '.');
        try { optBtns[idx].click(); } catch (e) {}
        return;
      }
      setStatus('I heard "' + (txt || 'something soft') + '" but could not match a choice. Say A, B, C or D, or say the words of an option.');
    }
    voiceBtn.addEventListener('click', function () {
      if (answered()) { setStatus('This check is already answered.'); return; }
      if (st.recognizing) { if (st.rec) st.rec.stop(); resetVoiceBtn(); setStatus('Voice answer stopped.'); return; }
      var rec = createRecognizer();
      if (!rec) { setStatus('Voice answers are not supported in this browser. Tap an option or type in the chat.'); return; }
      stopReading();
      st.rec = rec; st.recognizing = true;
      voiceBtn.setAttribute('aria-pressed', 'true');
      var l = voiceBtn.querySelector('.zl-read-label'); if (l) l.textContent = 'Listening... tap to stop';
      setStatus('Listening. Say A, B, C, D, or say the words of your answer.');
      rec.start(onVoiceResult, function (err) { resetVoiceBtn(); setStatus(recErrorMessage(err)); });
    });
    retryBtn.addEventListener('click', function () {
      stopReading();
      if (answered()) {
        setStatus('Asked Zivo for a fresh quick check.');
        askZivo('Give me one more untimed quick check like that one, with read-aloud options and voice answers.');
        return;
      }
      if (st.eliminated.length) { showAll(); return; }
      setStatus('Ready when you are. Choices are unlocked and nothing is timed.');
      try { qEl.focus && qEl.focus(); } catch (e) {}
    });
    st.openPanel = openPanel;
    st.updateNote = function () {
      note.textContent = prefs.fair_check
        ? 'Untimed and read aloud. Voice answers, replay and narrowing are on. This accommodation is saved for you.'
        : 'Untimed. Read-aloud, voice answers and narrowing stay on for this check. Turn on Fair Check in Learning settings to save this accommodation.';
    };
    st.updateNote();
    st.stopReading = stopReading;
    if (prefs.fair_check) { openPanel(true); card.dataset.zlFairAuto = '1'; }
    // Update state text if the quiz gets answered while the panel is open.
    try {
      var mo = new MutationObserver(function () {
        if (answered()) {
          if (st.rec && st.recognizing) { try { st.rec.stop(); } catch (e) {} resetVoiceBtn(); }
          narrowBtn.disabled = true; allBtn.disabled = true;
        }
      });
      mo.observe(card, { attributes: true, attributeFilter: ['data-answered', 'class'] });
    } catch (e) {}
  }
  function enhanceRowQuizzes(row) {
    if (!row || !row.querySelectorAll) return;
    var quizzes = row.querySelectorAll('.quiz');
    for (var i = 0; i < quizzes.length; i++) {
      if (quizzes[i].dataset.zlFairDone !== '1') { try { enhanceQuizCard(quizzes[i], null); } catch (e) {} }
    }
  }
  function updateFairPrefs() {
    Array.prototype.forEach.call(document.querySelectorAll('.quiz[data-zl-fair-done="1"]'), function (card) {
      if (card._zlFair && typeof card._zlFair.updateNote === 'function') card._zlFair.updateNote();
      if (prefs.fair_check && card._zlFair && card.dataset.zlFairAuto !== '1' && typeof card._zlFair.openPanel === 'function') {
        card.dataset.zlFairAuto = '1';
        if (card.querySelector('.zl-fair-panel') && card.querySelector('.zl-fair-panel').hidden) card._zlFair.openPanel(true);
      }
    });
  }

  /* ------------------------------------------------------------------ *
   * 12. Switch Path scanning
   * ------------------------------------------------------------------ */
  var scan = { on: false, timer: 0, items: [], index: 0, el: null, paused: false, pausedUntil: 0, bar: null, keyBound: false };
  var scanPrevMousedown = false;
  function syncSwitchPathPref() {
    if (prefs.switch_path && !scan.on) startSwitchPath();
    else if (!prefs.switch_path && scan.on) stopSwitchPath();
  }
  function visibleEl(n) {
    if (!n || n.hidden) return false;
    try { if (n.closest('[hidden], [aria-hidden="true"], .zl-eliminated')) return false; } catch (e) {}
    try { if (n.closest('#zl-scan-bar')) return false; } catch (e) {}
    try { return n.getClientRects().length > 0; } catch (e) { return false; }
  }
  function scanScopes() {
    var modal = null;
    try {
      var mods = document.querySelectorAll('.zl-acc-overlay [role="dialog"], .zl-modal[role="dialog"], .zl-modal, [role="dialog"][aria-modal="true"]');
      for (var i = 0; i < mods.length; i++) {
        var m = mods[i];
        if (m.id === 'zl-torch-live' || m.classList.contains('zl-sound-pop')) continue;
        if (m.getClientRects().length > 0 && m.querySelector('button, [href], input, textarea, select')) { modal = m; break; }
      }
    } catch (e) {}
    if (modal) return [modal];
    var out = [];
    ['#thread', '.composer-wrap'].forEach(function (sel) { var n = document.querySelector(sel); if (n) out.push(n); });
    var tb = document.getElementById('zl-torch-bar'); if (tb) out.push(tb);
    return out;
  }
  function scanSelector() {
    return 'button:not([disabled]):not([hidden]):not([tabindex="-1"]), a[href]:not([tabindex="-1"]), [role="button"]:not([aria-disabled="true"]), input:not([disabled]):not([type="hidden"]):not([tabindex="-1"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  }
  function rebuildScanItems(preserve) {
    if (!scan.on) return;
    var list = [];
    var scopes = scanScopes();
    scopes.forEach(function (scope) {
      var found;
      try { found = scope.querySelectorAll(scanSelector()); } catch (e) { found = []; }
      for (var i = 0; i < found.length; i++) {
        var n = found[i];
        if (n.closest && n.closest('#zl-scan-bar')) continue;
        if (n === scan.bar) continue;
        if (list.indexOf(n) >= 0) continue;
        if (!visibleEl(n)) continue;
        if (n.classList && n.classList.contains('zl-sound-dot')) continue;
        list.push(n);
      }
    });
    var prev = scan.el;
    var prevIdx = prev ? list.indexOf(prev) : -1;
    scan.items = list;
    if (preserve !== false && prevIdx >= 0) scan.index = prevIdx;
    else if (scan.index >= list.length) scan.index = Math.max(0, list.length - 1);
    if (scan.index < 0) scan.index = 0;
  }
  function scanLabelFor(n) {
    if (!n) return '';
    var t = n.getAttribute('aria-label') || n.textContent || n.getAttribute('title') || n.getAttribute('placeholder') || n.tagName || '';
    t = collapse(t);
    if (t.length > 64) t = t.slice(0, 61) + '...';
    return t || 'control';
  }
  function scanHighlight() {
    if (!scan.on) return;
    var prev = scan.el;
    if (prev && prev.classList) prev.classList.remove('zl-scan-target');
    rebuildScanItems(false);
    if (!scan.items.length) {
      scan.el = null;
      setScanStatus('No controls to scan right now.');
      return;
    }
    scan.index = ((scan.index % scan.items.length) + scan.items.length) % scan.items.length;
    scan.el = scan.items[scan.index];
    if (scan.el && scan.el.classList) scan.el.classList.add('zl-scan-target');
    var label = scanLabelFor(scan.el);
    setScanStatus((scan.index + 1) + ' of ' + scan.items.length + ': ' + label);
    try {
      var r = scan.el.getBoundingClientRect();
      var vh = window.innerHeight || document.documentElement.clientHeight || 800;
      if (r.top < 0 || r.bottom > vh) scan.el.scrollIntoView({ block: 'nearest', behavior: reduceMotion() ? 'auto' : 'smooth' });
    } catch (e) {}
  }
  function setScanStatus(text) {
    if (!scan.bar) return;
    var lbl = scan.bar.querySelector('.zl-scan-status');
    if (!lbl) return;
    var next = String(text || '');
    if (lbl.textContent === next && next) return;
    lbl.textContent = '';
    setTimeout(function () { if (lbl.isConnected) lbl.textContent = next; }, 25);
  }
  function scanTick() {
    scan.timer = 0;
    if (!scan.on) return;
    if (Date.now() < scan.pausedUntil) { scheduleScanTick(); return; }
    if (!scan.paused) {
      rebuildScanItems();
      if (scan.items.length) {
        scan.index = (scan.index + 1) % scan.items.length;
        scanHighlight();
      } else scanHighlight();
    }
    scheduleScanTick();
  }
  function scheduleScanTick() {
    if (!scan.on) return;
    if (scan.timer) clearTimeout(scan.timer);
    scan.timer = setTimeout(scanTick, 1200);
  }
  function restartScanTick() {
    if (!scan.on) return;
    if (scan.timer) { clearTimeout(scan.timer); scan.timer = 0; }
    scheduleScanTick();
  }
  function scanStep(dir) {
    if (!scan.on) return;
    if (scan.paused) { scan.paused = false; }
    rebuildScanItems(false);
    if (!scan.items.length) { setScanStatus('No controls to scan right now.'); return; }
    scan.index = ((scan.index + dir) % scan.items.length + scan.items.length) % scan.items.length;
    scanHighlight();
    restartScanTick();
  }
  function scanSelect() {
    if (!scan.on || !scan.el) return;
    var n = scan.el;
    if (!n.isConnected) { rebuildScanItems(); scanHighlight(); return; }
    var tag = (n.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      scan.paused = true;
      try { n.focus({ preventScroll: true }); } catch (e) { try { n.focus(); } catch (e2) {} }
      setScanStatus('Typing: ' + scanLabelFor(n) + '. Press Next to keep scanning.');
      return;
    }
    setScanStatus('Selected: ' + scanLabelFor(n));
    try { n.click(); } catch (e) {}
    scan.pausedUntil = Date.now() + 550;
    restartScanTick();
  }
  function onScanKey(e) {
    if (!scan.on) return;
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) {
      if (!(t.closest && t.closest('#zl-scan-bar'))) return;
    }
    if (e.repeat && (e.key === ' ' || e.key === 'Enter')) { e.preventDefault(); return; }
    if (e.key === ' ' || e.key === 'Spacebar' || e.key === 'Enter') {
      e.preventDefault(); e.stopPropagation();
      scanSelect();
      return;
    }
    if (e.key === 'ArrowRight') { e.preventDefault(); scanStep(1); return; }
    if (e.key === 'ArrowLeft') { e.preventDefault(); scanStep(-1); return; }
  }
  function buildScanBar() {
    var bar = el('div', 'zl-scan-bar');
    bar.id = 'zl-scan-bar';
    bar.setAttribute('role', 'region');
    bar.setAttribute('aria-label', 'Switch Path scanning');
    var status = el('span', 'zl-scan-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite'); status.setAttribute('aria-atomic', 'true');
    status.textContent = 'Switch Path on.';
    var controls = el('div', 'zl-scan-controls');
    controls.appendChild(btn('Back', 'zl-acc-btn', function () { scanStep(-1); }, { 'aria-label': 'Scan back to the previous control' }));
    controls.appendChild(btn('Select', 'zl-acc-btn is-primary', scanSelect, { 'aria-label': 'Select the highlighted control' }));
    controls.appendChild(btn('Next', 'zl-acc-btn', function () { scanStep(1); }, { 'aria-label': 'Scan to the next control' }));
    controls.appendChild(btn('Stop', 'zl-acc-btn', function () { setPref('switch_path', false); }, { 'aria-label': 'Turn Switch Path off' }));
    bar.append(status, controls);
    return bar;
  }
  function startSwitchPath() {
    scan.on = true;
    scan.paused = false;
    scan.index = 0;
    scan.pausedUntil = 0;
    if (!document.getElementById('zl-scan-bar')) {
      scan.bar = buildScanBar();
      var wrap = document.querySelector('.composer-wrap');
      var access = document.getElementById('zl-access-bar');
      if (wrap) wrap.insertBefore(scan.bar, access || wrap.firstChild);
      else document.body.appendChild(scan.bar);
    } else scan.bar = document.getElementById('zl-scan-bar');
    if (!scan.keyBound) {
      scan.keyBound = true;
      document.addEventListener('keydown', onScanKey, true);
    }
    rebuildScanItems();
    scanHighlight();
    if (scan.timer) clearTimeout(scan.timer);
    scan.timer = setTimeout(scanTick, 1200);
  }
  function stopSwitchPath() {
    scan.on = false;
    if (scan.timer) { clearTimeout(scan.timer); scan.timer = 0; }
    if (scan.el && scan.el.classList) scan.el.classList.remove('zl-scan-target');
    scan.el = null; scan.items = []; scan.index = 0; scan.paused = false;
    if (scan.bar && scan.bar.parentNode) scan.bar.parentNode.removeChild(scan.bar);
    scan.bar = null;
    if (scan.keyBound) { scan.keyBound = false; document.removeEventListener('keydown', onScanKey, true); }
    Array.prototype.forEach.call(document.querySelectorAll('.zl-scan-target'), function (n) { n.classList.remove('zl-scan-target'); });
  }

  /* ------------------------------------------------------------------ *
   * 13. Open Door: Kids' Garden
   * ------------------------------------------------------------------ */
  var kidsExitBtn = null;
  var kidsPinAutoOpened = false;
  var kidsSetupOpen = false;
  function fnvPin(pin) {
    var h = 2166136261;
    var s = 'zivo-kids:' + String(pin || '');
    for (var i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = (h * 16777619) >>> 0;
    }
    return ('00000000' + h.toString(16)).slice(-8);
  }
  function hashPin(pin) {
    var p = String(pin || '');
    try {
      if (window.crypto && window.crypto.subtle && typeof window.TextEncoder === 'function') {
        return window.crypto.subtle.digest('SHA-256', new TextEncoder().encode('zivo-kids:' + p)).then(function (buf) {
          var arr = Array.prototype.slice.call(new Uint8Array(buf));
          return 'sha256:' + arr.map(function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
        }).catch(function () { return 'fnv:' + fnvPin(p); });
      }
    } catch (e) {}
    return Promise.resolve('fnv:' + fnvPin(p));
  }
  function kidsModeOn() { return !!prefs.kids_mode; }
  function syncKidsMode() {
    var on = kidsModeOn();
    if (on) {
      if (!kidsExitBtn || !kidsExitBtn.isConnected) {
        kidsExitBtn = btn('Grown-ups', 'zl-kids-exit', function () { openKidsExitFlow('exit'); }, { id: 'zl-kids-exit', 'aria-label': 'Grown-up exit. PIN needed to leave Kids Garden.' });
        document.body.appendChild(kidsExitBtn);
      }
      kidsExitBtn.hidden = false;
      Array.prototype.forEach.call(document.querySelectorAll('.zivo-upload-btn, .zivo-upload-input, .zivo-upload-tray, .zivo-upload-list, .zivo-upload-notice'), function (n) {
        if (!n.dataset.zlKidsInert) { n.dataset.zlKidsInert = '1'; n.setAttribute('inert', ''); n.setAttribute('aria-hidden', 'true'); }
      });
      Array.prototype.forEach.call(document.querySelectorAll('#thread .ai-text a, #thread .sources a'), function (a) {
        if (!a.dataset.zlKidsLink) { a.dataset.zlKidsLink = '1'; a.setAttribute('tabindex', '-1'); }
      });
      if (!lsGet(PIN_KEY) && !kidsPinAutoOpened && !kidsSetupOpen) {
        kidsPinAutoOpened = true;
        setTimeout(function () { if (kidsModeOn() && !lsGet(PIN_KEY)) openKidsExitFlow('setup'); }, 500);
      }
    } else {
      kidsPinAutoOpened = false;
      if (kidsExitBtn && kidsExitBtn.parentNode) kidsExitBtn.parentNode.removeChild(kidsExitBtn);
      kidsExitBtn = null;
      Array.prototype.forEach.call(document.querySelectorAll('[data-zl-kids-inert]'), function (n) {
        delete n.dataset.zlKidsInert; n.removeAttribute('inert'); n.removeAttribute('aria-hidden');
      });
      Array.prototype.forEach.call(document.querySelectorAll('[data-zl-kids-link]'), function (a) {
        delete a.dataset.zlKidsLink; a.removeAttribute('tabindex');
      });
    }
  }
  function installKidsLinkGuard() {
    document.addEventListener('click', function (e) {
      if (!prefs.kids_mode) return;
      var t = e.target;
      if (!t || !t.closest) return;
      var a = t.closest('#thread .ai-text a, #thread .sources a');
      if (!a) return;
      e.preventDefault();
      e.stopPropagation();
      zlToast('Links are off in Kids Garden.');
    }, true);
  }
  function disableKidsMode(text) {
    prefs.kids_mode = false; prefsKnown = true;
    applyAll();
    zlApi('prefs_set', { prefs: { kids_mode: false } }).then(function (res) {
      if (res && res.prefs && typeof res.prefs === 'object') { prefs = normalizePrefs(res.prefs); prefsKnown = true; applyAll(); }
    });
    zlToast(text || 'Kids Garden closed.');
  }
  function kidsBody(m) {
    var b = m.body;
    b.textContent = '';
    return b;
  }
  function openKidsExitFlow(view) {
    kidsSetupOpen = true;
    var m = openDialog({
      title: view === 'setup' ? "Grown-ups: set an exit PIN" : (view === 'handoff' ? 'Hand to a grown-up' : 'Grown-up exit'),
      kicker: "Kids' Garden",
      onClose: function () { kidsSetupOpen = false; }
    });
    renderKidsFlow(m, view);
  }
  function renderKidsFlow(m, view) {
    var b = kidsBody(m);
    if (view === 'handoff') {
      b.appendChild(el('p', 'zl-acc-p', "Hand the device to a grown-up. They can enter the exit PIN, or ask you to close the app for now."));
      var hActs = el('div', 'zl-acc-actions');
      hActs.appendChild(btn('Enter PIN', 'zl-acc-btn is-primary', function () { renderKidsFlow(m, lsGet(PIN_KEY) ? 'exit' : 'setup'); }, { 'aria-label': 'Enter the grown-up exit PIN' }));
      hActs.appendChild(btn('Stay in Kids Garden', 'zl-acc-btn', function () { m.close(); }, { 'aria-label': 'Stay in Kids Garden' }));
      b.appendChild(hActs);
      setTimeout(function () { try { hActs.querySelector('button').focus(); } catch (e) {} }, 30);
      return;
    }
    if (view === 'setup') {
      b.appendChild(el('p', 'zl-acc-p', "Kids' Garden hides uploads, links and advanced menus. To leave Kids' Garden, a grown-up enters a 4 to 6 digit PIN. Only a hash of the PIN is stored on this device, never the numbers themselves."));
      var f1Id = uid('zl-pin1'), f2Id = uid('zl-pin2');
      var l1 = el('label', 'zl-acc-field', 'Choose a 4 to 6 digit PIN'); l1.setAttribute('for', f1Id);
      var i1 = el('input', 'zl-acc-input zl-pin-input'); i1.id = f1Id; i1.type = 'password'; i1.inputMode = 'numeric'; i1.autocomplete = 'off'; i1.maxLength = 6; i1.pattern = '[0-9]*';
      var l2 = el('label', 'zl-acc-field', 'Confirm the PIN'); l2.setAttribute('for', f2Id);
      var i2 = el('input', 'zl-acc-input zl-pin-input'); i2.id = f2Id; i2.type = 'password'; i2.inputMode = 'numeric'; i2.autocomplete = 'off'; i2.maxLength = 6; i2.pattern = '[0-9]*';
      var msg = el('p', 'zl-acc-note'); msg.setAttribute('role', 'status'); msg.setAttribute('aria-live', 'polite');
      var acts = el('div', 'zl-acc-actions');
      var save = btn('Save PIN', 'zl-acc-btn is-primary', function () {
        var p1 = i1.value.trim(), p2 = i2.value.trim();
        if (!/^[0-9]{4,6}$/.test(p1)) { msg.textContent = 'Use 4 to 6 digits for the PIN.'; try { i1.focus(); } catch (e) {} return; }
        if (p1 !== p2) { msg.textContent = 'The two PINs do not match. Try again.'; try { i2.focus(); } catch (e) {} return; }
        save.disabled = true;
        hashPin(p1).then(function (h) {
          lsSet(PIN_KEY, h);
          save.disabled = false;
          m.close();
          zlToast('Exit PIN saved on this device.');
        });
      }, { 'aria-label': 'Save the grown-up exit PIN' });
      var cancel = btn('Cancel', 'zl-acc-btn', function () {
        m.close();
        if (!lsGet(PIN_KEY) && kidsModeOn()) disableKidsMode('Kids Garden closed without a PIN.');
      }, { 'aria-label': 'Cancel and leave Kids Garden' });
      acts.append(save, cancel);
      b.append(l1, i1, l2, i2, msg, acts);
      setTimeout(function () { try { i1.focus(); } catch (e) {} }, 30);
      return;
    }
    // exit view
    if (!lsGet(PIN_KEY)) { renderKidsFlow(m, 'setup'); return; }
    b.appendChild(el('p', 'zl-acc-p', 'Enter the grown-up PIN to leave Kids Garden.'));
    var pinId = uid('zl-pin-exit');
    var lp = el('label', 'zl-acc-field', 'Grown-up PIN'); lp.setAttribute('for', pinId);
    var inp = el('input', 'zl-acc-input zl-pin-input'); inp.id = pinId; inp.type = 'password'; inp.inputMode = 'numeric'; inp.autocomplete = 'off'; inp.maxLength = 6; inp.pattern = '[0-9]*';
    var msg2 = el('p', 'zl-acc-note'); msg2.setAttribute('role', 'status'); msg2.setAttribute('aria-live', 'polite');
    var acts2 = el('div', 'zl-acc-actions');
    var unlock = btn('Unlock and exit', 'zl-acc-btn is-primary', function () {
      var p = inp.value.trim();
      if (!/^[0-9]{4,6}$/.test(p)) { msg2.textContent = 'Enter the 4 to 6 digit PIN.'; return; }
      unlock.disabled = true;
      hashPin(p).then(function (h) {
        unlock.disabled = false;
        if (h === lsGet(PIN_KEY)) {
          m.close();
          disableKidsMode('Kids Garden closed.');
        } else {
          msg2.textContent = 'That PIN is not right. Try again.';
          inp.value = '';
          try { inp.focus(); } catch (e) {}
        }
      });
    }, { 'aria-label': 'Unlock and leave Kids Garden' });
    var hand = btn('Hand to a grown-up', 'zl-acc-btn', function () { renderKidsFlow(m, 'handoff'); }, { 'aria-label': 'Hand the device to a grown-up' });
    var stay = btn('Stay in Kids Garden', 'zl-acc-btn', function () { m.close(); }, { 'aria-label': 'Stay in Kids Garden' });
    acts2.append(unlock, hand, stay);
    b.append(lp, inp, msg2, acts2);
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); unlock.click(); } });
    setTimeout(function () { try { inp.focus(); } catch (e) {} }, 30);
  }

  /* ------------------------------------------------------------------ *
   * 14. Open Door: Call Mode
   * ------------------------------------------------------------------ */
  var callPanel = null;
  var callSlow = false;
  var callRepeatOn = false;
  var callRepeatTimer = 0;
  var callLastLive = '';
  var callStatusText = '';
  function callSpeakOpts() { return { speed: callSlow ? 0.75 : 1 }; }
  function setCallSlow(on) {
    callSlow = !!on;
    var rate = callSlow ? 0.75 : 1;
    var a = getAudioEl();
    if (a) {
      try { a.defaultPlaybackRate = rate; } catch (e) {}
      try { a.playbackRate = rate; } catch (e) {}
    }
    if (callPanel) {
      var sb = callPanel.querySelector('[data-zl-call="slow"]');
      if (sb) {
        sb.setAttribute('aria-pressed', callSlow ? 'true' : 'false');
        var lbl = sb.querySelector('.zl-read-label'); if (lbl) lbl.textContent = callSlow ? 'Slower: on' : 'Slower: off';
      }
      var st = callPanel.querySelector('[data-zl-call="status"]');
      if (st) { st.textContent = ''; setTimeout(function () { if (st.isConnected) st.textContent = callSlow ? 'Slower speech is on.' : 'Normal speech speed.'; }, 20); }
    }
    callStatusText = callSlow ? 'Slower speech is on.' : 'Normal speech speed.';
  }
  function resetCallRepeat() {
    callRepeatOn = false;
    if (callRepeatTimer) { clearTimeout(callRepeatTimer); callRepeatTimer = 0; }
    if (callPanel) {
      var rb = callPanel.querySelector('[data-zl-call="repeat"]');
      if (rb) {
        rb.setAttribute('aria-pressed', 'false');
        var lbl = rb.querySelector('.zl-read-label'); if (lbl) lbl.textContent = 'Repeat last answer';
      }
    }
  }
  function callLiveText() {
    var rows = completeRows();
    var ai = rows.length ? rows[rows.length - 1] : null;
    var aiText = ai ? rowSpeakText(ai) : '';
    var users = document.querySelectorAll('#thread .msg.user:not(.live-msg)');
    var lastU = users.length ? collapse(nodePlain(users[users.length - 1].querySelector('.bubble') || users[users.length - 1])) : '';
    return { ai: aiText, aiRow: ai, you: lastU };
  }
  function updateCallLive() {
    if (!callPanel || !prefs.call_mode) return;
    var d = callLiveText();
    var sig = d.you + '||' + d.ai;
    if (sig === callLastLive) return;
    callLastLive = sig;
    var youEl = callPanel.querySelector('.zl-call-you');
    var aiEl = callPanel.querySelector('.zl-call-zivo');
    if (youEl) { youEl.textContent = d.you || 'Your question will appear here.'; }
    if (aiEl) {
      aiEl.textContent = d.ai || 'Start the call and ask your question. Zivo will answer one question at a time.';
    }
  }
  function callStatus(label) {
    if (!callPanel) return;
    callStatusText = label;
    var st = callPanel.querySelector('[data-zl-call="status"]');
    if (st) {
      if (st.textContent === label) return;
      st.textContent = '';
      setTimeout(function () { if (st.isConnected) st.textContent = label; }, 20);
    }
    var start = callPanel.querySelector('[data-zl-call="start"]');
    var end = callPanel.querySelector('[data-zl-call="end"]');
    var active = bodyHas('voice-open');
    if (start) { start.disabled = active; start.setAttribute('aria-disabled', active ? 'true' : 'false'); }
    if (end) end.setAttribute('aria-disabled', (!active && voiceState() === 'idle') ? 'true' : 'false');
  }
  function updateCallStatusFromBody() {
    if (!callPanel || !prefs.call_mode) return;
    if (bodyHas('voice-open')) {
      var s = voiceState();
      if (s === 'listening') callStatus('Listening. Take your time.');
      else if (s === 'thinking') callStatus('Thinking.');
      else if (s === 'speaking') callStatus('Zivo is speaking.');
      else callStatus('Your turn.');
    } else {
      var prev = callStatusText;
      if (prev && prev.indexOf('Call') === -1 && prev.indexOf('speech') === -1) callStatus('Ready for a call.');
    }
  }
  function callStart() {
    if (bodyHas('voice-open')) return;
    if (typeof window.enterVoiceMode !== 'function') {
      callStatus('Voice is not available in this layout. Leave Call Mode to type.');
      zlToast('Voice controls are not available right now.');
      return;
    }
    callStatus('Starting call...');
    try { callGlobal('enterVoiceMode', []); } catch (e) {}
    setTimeout(function () {
      try {
        if (typeof window.startRecording === 'function') window.startRecording({ fromOrb: true });
        else {
          var wb = document.getElementById('waveBtn');
          if (wb && !wb.disabled) wb.click();
        }
      } catch (e) {}
      updateCallStatusFromBody();
    }, 120);
  }
  function callEnd() {
    resetCallRepeat();
    stopSpeak();
    if (bodyHas('voice-open')) {
      if (typeof window.exitVoiceMode === 'function') { try { window.exitVoiceMode(); } catch (e) {} }
      else {
        var eb = document.getElementById('voiceEndBtn');
        if (eb) { try { eb.click(); } catch (e) {} }
      }
    }
    callStatus('Call ended. Your answer will appear here.');
    setTimeout(updateCallLive, 1600);
  }
  function callRepeat() {
    if (callRepeatOn) { cancelCallAudio(); resetCallRepeat(); callStatus('Repeat stopped.'); return; }
    var d = callLiveText();
    if (!d.ai) { callStatus('No answer to repeat yet. Start the call and ask a question.'); return; }
    resetCallRepeat();
    cancelCallAudio();
    var ok = doSpeak(d.ai, callSpeakOpts());
    if (!ok) { callStatus('Read aloud is not available right now.'); return; }
    callRepeatOn = true;
    var rb = callPanel && callPanel.querySelector('[data-zl-call="repeat"]');
    if (rb) {
      rb.setAttribute('aria-pressed', 'true');
      var lbl = rb.querySelector('.zl-read-label'); if (lbl) lbl.textContent = 'Stop repeat';
    }
    callStatus('Repeating the last answer.');
    callRepeatTimer = setTimeout(function () { if (callRepeatOn) resetCallRepeat(); }, clamp(d.ai.split(/\s+/).length / 2.2 * 1000 + 1500, 2500, 240000));
  }
  function callRecapText() {
    var out = [];
    try {
      var thread = document.getElementById('thread');
      if (thread) {
        var kids = thread.children;
        for (var i = 0; i < kids.length; i++) {
          var n = kids[i];
          if (!n.classList || !n.classList.contains('msg')) continue;
          if (n.hidden || n.classList.contains('is-working') || n.classList.contains('streaming-answer')) continue;
          if (n.classList.contains('user')) {
            var b = n.querySelector('.bubble');
            var ut = b ? collapse(nodePlain(b)) : '';
            if (ut) out.push({ who: 'You', text: ut });
          } else if (n.classList.contains('ai')) {
            var at = rowSpeakText(n);
            if (at) out.push({ who: 'Zivo', text: at });
          }
        }
      }
    } catch (e) {}
    var tail = out.slice(-8);
    var text = tail.map(function (e) { return e.who + ': ' + e.text; }).join('\n\n');
    return { entries: tail, text: text };
  }
  function callRecap() {
    var data = callRecapText();
    var m = openDialog({
      title: 'Large-print recap', kicker: 'Call Mode', wide: true,
      onClose: function () { stopSpeak(); }
    });
    var b = m.body;
    b.textContent = '';
    b.appendChild(el('p', 'zl-acc-p', 'A big-print recap of the most recent questions and answers. Nothing here is timed.'));
    var controls = el('div', 'zl-acc-actions');
    var readBtn = btn('Read recap aloud', 'zl-acc-btn is-primary', null, { 'aria-label': 'Read the recap aloud', pressed: false });
    readBtn.textContent = '';
    readBtn.appendChild(el('span', 'zl-read-label', 'Read recap aloud'));
    if (!data.text) readBtn.disabled = true;
    readBtn.addEventListener('click', function () {
      if (!data.text) return;
      toggleReadButton(readBtn, data.text, callSpeakOpts(), 'Read recap aloud', 'Stop reading');
    });
    var close = btn('Close', 'zl-acc-btn', function () { m.close(); }, { 'aria-label': 'Close recap' });
    controls.append(readBtn, close);
    b.appendChild(controls);
    var wrap = el('div', 'zl-call-recap');
    if (!data.entries.length) wrap.appendChild(el('p', 'zl-acc-empty', 'Nothing to recap yet. Ask your first question on the call.'));
    else data.entries.forEach(function (e) {
      var row = el('div', 'zl-call-recap-row');
      row.appendChild(el('div', 'zl-call-recap-who', e.who));
      row.appendChild(el('p', 'zl-call-recap-text', e.text));
      wrap.appendChild(row);
    });
    b.appendChild(wrap);
    setTimeout(function () { try { readBtn.focus({ preventScroll: true }); } catch (e) {} }, 30);
  }
  function leaveCallMode() {
    resetCallRepeat(); stopSpeak();
    if (bodyHas('voice-open')) { if (typeof window.exitVoiceMode === 'function') { try { window.exitVoiceMode(); } catch (e) {} } }
    setPref('call_mode', false);
  }
  function buildCallPanel() {
    var p = el('section', 'zl-call-panel');
    p.id = 'zl-call-panel';
    p.setAttribute('role', 'region');
    p.setAttribute('aria-label', 'Call Mode');
    var head = el('header', 'zl-call-head');
    head.appendChild(el('div', 'zl-call-kicker', 'Call Mode'));
    var status = el('div', 'zl-call-status');
    status.setAttribute('data-zl-call', 'status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite'); status.setAttribute('aria-atomic', 'true');
    status.textContent = 'Ready for a call.';
    head.appendChild(status);
    head.appendChild(btn('Leave call layout', 'zl-acc-btn zl-call-leave', function () { leaveCallMode(); }, { 'aria-label': 'Leave Call Mode layout and return to the normal chat' }));
    p.appendChild(head);
    var live = el('div', 'zl-call-live');
    var youLab = el('div', 'zl-call-label', 'You asked');
    var you = el('p', 'zl-call-you');
    you.textContent = 'Your question will appear here.';
    var aiLab = el('div', 'zl-call-label', 'Zivo answered');
    var ai = el('p', 'zl-call-zivo');
    ai.setAttribute('aria-live', 'polite'); ai.setAttribute('aria-atomic', 'true');
    ai.textContent = 'Start the call and ask your question. Zivo will answer one question at a time.';
    live.append(youLab, you, aiLab, ai);
    p.appendChild(live);
    var actions = el('div', 'zl-call-actions');
    var start = btn('Start call', 'zl-acc-btn is-primary zl-call-giant', callStart, { 'data-zl-call': 'start', 'aria-label': 'Start the call and begin speaking' });
    var end = btn('End call', 'zl-acc-btn zl-call-giant zl-call-end', callEnd, { 'data-zl-call': 'end', 'aria-label': 'End the call', 'aria-disabled': 'true' });
    actions.append(start, end);
    p.appendChild(actions);
    var tools = el('div', 'zl-call-tools');
    var slow = btn('Slower: off', 'zl-acc-btn zl-call-tool', function () { setCallSlow(!callSlow); }, { 'data-zl-call': 'slow', 'aria-label': 'Slow down Zivo speech', pressed: false });
    slow.textContent = '';
    slow.appendChild(el('span', 'zl-read-label', 'Slower: off'));
    var rep = btn('Repeat last answer', 'zl-acc-btn zl-call-tool', callRepeat, { 'data-zl-call': 'repeat', 'aria-label': 'Repeat the last answer', pressed: false });
    rep.textContent = '';
    rep.appendChild(el('span', 'zl-read-label', 'Repeat last answer'));
    var recap = btn('Recap', 'zl-acc-btn zl-call-tool', callRecap, { 'data-zl-call': 'recap', 'aria-label': 'Open the large-print recap' });
    tools.append(slow, rep, recap);
    p.appendChild(tools);
    p.appendChild(el('p', 'zl-call-hint', 'One question at a time. No timers. Take all the time you need.'));
    return p;
  }
  function syncCallMode() {
    var on = !!prefs.call_mode;
    if (on) {
      if (!callPanel || !callPanel.isConnected) {
        callPanel = buildCallPanel();
        document.body.appendChild(callPanel);
      }
      callLastLive = '';
      updateCallLive();
      updateCallStatusFromBody();
      var sb = callPanel.querySelector('[data-zl-call="slow"]');
      if (sb) {
        sb.setAttribute('aria-pressed', callSlow ? 'true' : 'false');
        var lbl = sb.querySelector('.zl-read-label'); if (lbl) lbl.textContent = callSlow ? 'Slower: on' : 'Slower: off';
      }
      if (bodyHas('voice-open')) updateCallStatusFromBody();
    } else {
      resetCallRepeat(); callLastLive = '';
      if (callSlow) setCallSlow(false);
      if (callPanel && callPanel.parentNode) callPanel.parentNode.removeChild(callPanel);
      callPanel = null;
    }
  }

  /* ------------------------------------------------------------------ *
   * 15. Body observer + boot
   * ------------------------------------------------------------------ */
  var bodyObserver = null;
  function installBodyObserver() {
    if (!window.MutationObserver || !document.body) return;
    if (bodyObserver) bodyObserver.disconnect();
    bodyObserver = new MutationObserver(function () {
      try { updateStateStrip(); } catch (e) {}
      try { updateCallStatusFromBody(); } catch (e) {}
      try { if (prefs.kids_mode) syncKidsMode(); } catch (e) {}
    });
    try { bodyObserver.observe(document.body, { attributes: true, attributeFilter: ['data-state', 'class'] }); } catch (e) {}
  }
  function registerZL() {
    var z = ZL();
    if (!z) return false;
    if (!registerZL.done) {
      registerZL.done = true;
      try { if (typeof z.onState === 'function') z.onState(handleState); } catch (e) {}
      try {
        if (typeof z.onReply === 'function') z.onReply(function (row, opts) { try { if (row) mountReply(row, opts || {}); } catch (e) {} });
      } catch (e) {}
      try {
        if (z.state && typeof z.state === 'object') handleState(z.state);
      } catch (e) {}
      try { if (typeof z.refreshState === 'function') z.refreshState(); } catch (e) {}
    }
    return true;
  }
  function fallbackPrefs() {
    if (ZL()) return;
    try {
      if (typeof fetch !== 'function') return;
      fetch('/api/learning/prefs', { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } })
        .then(function (r) { return r.ok ? r.json().catch(function () { return {}; }) : {}; })
        .then(function (d) {
          if (d && d.prefs && typeof d.prefs === 'object' && !prefsKnown) handleState({ prefs: d.prefs });
        }).catch(function () {});
      var sid = getSid();
      if (sid) {
        fetch('/api/learning/state?session_id=' + encodeURIComponent(sid), { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } })
          .then(function (r) { return r.ok ? r.json().catch(function () { return {}; }) : {}; })
          .then(function (d) {
            if (d && d.state && typeof d.state === 'object') {
              var st = d.state;
              if (st.prefs) prefs = normalizePrefs(st.prefs), prefsKnown = true;
              if (Array.isArray(st.tricky_words)) localTricky = st.tricky_words.map(function (w) { return collapse(String(w || '')).toLowerCase(); }).filter(Boolean);
              if (Array.isArray(st.parked)) syncParkedFromState(st.parked);
              applyAll();
            }
          }).catch(function () {});
      }
    } catch (e) {}
  }
  var booted = false;
  function boot() {
    if (booted) return;
    booted = true;
    injectCss();
    ensureStateStrip();
    ensureAccessBar();
    installBodyObserver();
    installThreadObserver();
    installSoundListeners();
    installKidsLinkGuard();
    installDoChatWrap();
    installQuizWrap();
    // State wiring.
    try { document.addEventListener('zivo-learning-state', function (e) { try { handleState(e && e.detail); } catch (err) {} }); } catch (e) {}
    try { window.addEventListener('zivo-learning-state', function (e) { try { handleState(e && e.detail); } catch (err) {} }); } catch (e) {}
    try { document.addEventListener('zivo-learning-prefs', function (e) { if (e && e.detail) handleState({ prefs: e.detail }); }); } catch (e) {}
    registerZL();
    fallbackPrefs();
    applyAll();
    // Inform any already mounted rows (for example if ZL was slow to load).
    if (prefs.fair_check) updateFairPrefs();
    // Poll briefly for late globals (window.doChat, window.buildQuiz, window.ZivoLearning).
    var tries = 0;
    var timer = setInterval(function () {
      tries++;
      var z = ZL();
      if (z) registerZL();
      if (!origDoChat) installDoChatWrap();
      if (!quizWrapped) installQuizWrap();
      if ((z && origDoChat && quizWrapped) || tries > 120) clearInterval(timer);
    }, 250);
  }
  if (document.readyState === 'loading') {
    try { document.addEventListener('DOMContentLoaded', boot, { once: true }); } catch (e) { setTimeout(boot, 0); }
  } else {
    boot();
  }

  window.ZivoLearningAccess = {
    version: VERSION,
    installed: true,
    prefs: function () { return normalizePrefs(prefs); },
    setPref: setPref,
    openParkedTray: openParkedTray,
    openTrickyTray: openTrickyTray,
    syllables: syllableSplit,
    texToWords: texToWords,
    texToNemeth: texToNemeth,
    openPlainText: openPlainText,
    refresh: function () { applyAll(); scheduleScan(); }
  };
})();
