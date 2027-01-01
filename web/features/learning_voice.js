/* Zivo Learning Chat - Voice and audio learning module (section E).
   Owns: Steerable Speech strip, Wait-Time / Think-Aloud, Echo Arm (Shadow Coach),
   Walk and Recall, Two-Host Recap, Say-It-Exam, Hum-Built mnemonic hooks,
   Whisper Class, Jot a Thought, Point-and-Speak walkthrough hook and the
   compact Voice tools launcher. Additive, ASCII only, no innerHTML with data. */
(function () {
  'use strict';

  var LS_THINK = 'zivo-think-aloud';
  var LS_WHISPER = 'zivo-whisper-class';
  var MNEM_SELECTOR = '.zl-mnemonic, .zl-mnemonic-card, [data-zl-mnemonic], .zl-mnemonic-scene';
  var DIAGRAM_SELECTOR = '.diagram-card, .zl-diagram, .zl-diagram-card, .zl-visual, [data-zl-diagram]';
  var FILLER_PHRASES = ['you know', 'i mean', 'kind of', 'sort of', 'basically', 'literally', 'actually', 'honestly', 'um', 'uh', 'erm', 'ah', 'hmm', 'mmm', 'like', 'well'];
  var BACKCHANNEL_RE = /^((mm+|mhm+|umm+|uh-huh|uh huh|uh-?hum|mm-hm+|mm hmm+|mm hm|okay|ok|right|yeah|yes|yep|yup|sure|alright|got it|hmm+|mm-hmm)[\s.,!?]*)+$/i;
  var BARGE_MAX_RESTARTS = 6;
  var BARGE_RETRY_BASE_MS = 350;
  var BARGE_RETRY_MAX_MS = 4000;
  var BARGE_COMMAND_ONLY_RE = /^(?:(?:please|hey zivo|zivo|ok|okay)\s+)*(?:stop|enough|be quiet|cancel that|slower|slow down|more slowly|too fast|(?:go )?back(?: one)?(?: idea| sentence| step)?|example|(?:give (?:me )?)?(?:a |an? )?(?:(?:quick|concrete)\s+)*example|wait(?: a (?:second|sec|secs|minute|moment))?|hold on|pause|hang on)(?:\s+(?:please|now|zivo))?$/i;
  var CHAPTER_NAMES = ['Where we started', 'The big idea', 'Step by step', 'A common trap', 'Your turn'];

  var V = {
    launched: false,
    attached: false,
    attachedAt: 0,
    startedAt: Date.now(),
    whisper: false,
    think: false,
    mode: '',
    serverWhisper: null,
    serverThink: null,
    volumeBeforeWhisper: null,
    prefsInit: false,
    el: {},
    pendingNodes: [],
    scanTimer: 0,
    modalSeq: 0,
    cardWalk: (typeof WeakMap !== 'undefined') ? new WeakMap() : null,
    observer: null
  };

  // ---------------------------------------------------------------------------
  // Tiny DOM and safety helpers
  // ---------------------------------------------------------------------------
  function ce(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function mkBtn(text, cls, ariaLabel, onClick) {
    var b = ce('button', cls || 'zl-lv-btn', text);
    b.type = 'button';
    if (ariaLabel) b.setAttribute('aria-label', ariaLabel);
    if (typeof onClick === 'function') b.addEventListener('click', onClick);
    return b;
  }

  function clearNode(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function getZL() {
    try { return window.ZivoLearning || null; } catch (e) { return null; }
  }

  function appAudio() {
    try { if (typeof audioEl !== 'undefined' && audioEl) return audioEl; } catch (e) {}
    return null;
  }

  function appVoiceMode() {
    try { return typeof voiceMode !== 'undefined' && !!voiceMode; } catch (e) { return false; }
  }

  function appVoiceEnabled() {
    try { return typeof voiceEnabled !== 'undefined' && !!voiceEnabled; } catch (e) { return false; }
  }

  function appStateName() {
    try { return typeof state !== 'undefined' ? String(state) : ''; } catch (e) { return ''; }
  }

  function vsid() {
    var zl = getZL();
    if (zl && typeof zl.sid === 'function') {
      try { var s = zl.sid(); if (s) return String(s); } catch (e) {}
    }
    try { if (typeof sessionId !== 'undefined' && sessionId) return String(sessionId); } catch (e) {}
    return '';
  }

  function isTutorPage() {
    var pg = document.body && document.body.dataset ? document.body.dataset.page : '';
    return !pg || pg === 'tutor';
  }

  function isModalOpen() {
    try {
      return !!document.querySelector('.zl-lv-overlay, .zl-modal-overlay, [role="dialog"]:not([hidden])');
    } catch (e) { return false; }
  }

  function readStore(key) {
    try {
      var v = localStorage.getItem(key);
      if (v === null) return null;
      return v === '1';
    } catch (e) { return null; }
  }

  function writeStore(key, on) {
    try { localStorage.setItem(key, on ? '1' : '0'); } catch (e) {}
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, Math.max(0, ms || 0)); });
  }

  function vtoast(msg) {
    var text = String(msg === undefined || msg === null ? '' : msg);
    var zl = getZL();
    if (zl && typeof zl.toast === 'function') {
      try { zl.toast(text); } catch (e) {}
    } else if (typeof window.toast === 'function') {
      try { window.toast(text); } catch (e) {}
    } else {
      var t = document.getElementById('zlVoiceToast');
      if (!t) {
        t = ce('div', 'zl-voice-toast');
        t.id = 'zlVoiceToast';
        t.setAttribute('role', 'status');
        t.setAttribute('aria-live', 'polite');
        document.body.appendChild(t);
      }
      t.textContent = text;
      t.classList.add('is-show');
      clearTimeout(vtoast._timer);
      vtoast._timer = setTimeout(function () { t.classList.remove('is-show'); }, 3200);
    }
    var el = document.getElementById('toast');
    if (el) {
      if (V.whisper) el.classList.add('zl-quiet-toast');
      else el.classList.remove('zl-quiet-toast');
    }
  }

  function vask(text) {
    var clean = String(text === undefined || text === null ? '' : text).trim();
    if (!clean) return;
    var zl = getZL();
    if (zl && typeof zl.ask === 'function') {
      try { zl.ask(clean); return; } catch (e) {}
    }
    if (typeof window.askFollowUp === 'function') {
      try { window.askFollowUp(clean); return; } catch (e) {}
    }
    var inp = document.getElementById('input');
    if (!inp) return;
    inp.value = clean;
    try { inp.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    var send = document.getElementById('sendBtn');
    if (send && !send.disabled) {
      try { send.click(); return; } catch (e) {}
    }
    var form = inp.closest ? inp.closest('form') : null;
    if (form) {
      try {
        if (typeof form.requestSubmit === 'function') form.requestSubmit();
        else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      } catch (e) {}
    }
  }

  function vapi(action, payload) {
    var zl = getZL();
    if (zl && typeof zl.api === 'function') {
      try {
        var p = zl.api(action, payload || {});
        if (p && typeof p.then === 'function') {
          return p.then(function (d) { return (d && typeof d === 'object') ? d : {}; }, function () { return {}; });
        }
        return Promise.resolve((p && typeof p === 'object') ? p : {});
      } catch (e) {}
    }
    return Promise.resolve({});
  }

  function postJson(url, body) {
    try {
      return fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {})
      }).then(function (r) {
        if (!r || !r.ok) return {};
        return r.json().catch(function () { return {}; });
      }, function () { return {}; });
    } catch (e) { return Promise.resolve({}); }
  }

  function localPlain(s) {
    var t = String(s === undefined || s === null ? '' : s);
    t = t.replace(/\[\[LESSON\]\][\s\S]*?\[\[\/LESSON\]\]/g, ' ');
    t = t.replace(/```[\s\S]*?```/g, ' ');
    t = t.replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1');
    t = t.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
    t = t.replace(/`([^`]*)`/g, '$1');
    t = t.replace(/[*_~#>|]+/g, ' ');
    t = t.replace(/\\[a-zA-Z]+/g, ' ');
    t = t.replace(/\s+/g, ' ').trim();
    return t;
  }

  function vplain(s) {
    var zl = getZL();
    if (zl && typeof zl.plain === 'function') {
      try { var p = zl.plain(String(s === undefined || s === null ? '' : s)); if (p !== undefined && p !== null) return String(p).trim(); } catch (e) {}
    }
    return localPlain(s);
  }

  function replyTextOf(row) {
    if (!row) return '';
    try {
      if (typeof row._replyText === 'string' && row._replyText) return row._replyText;
      var tx = row.querySelector ? row.querySelector('.ai-text') : null;
      if (tx) return String(tx.textContent || '');
      return String(row.textContent || '');
    } catch (e) { return ''; }
  }

  function lastAiRow() {
    try {
      var rows = document.querySelectorAll('#thread .msg.ai');
      return rows.length ? rows[rows.length - 1] : null;
    } catch (e) { return null; }
  }

  function lastUserRow() {
    try {
      var rows = document.querySelectorAll('#thread .msg.user');
      return rows.length ? rows[rows.length - 1] : null;
    } catch (e) { return null; }
  }

  function truncateText(text, max) {
    var t = String(text === undefined || text === null ? '' : text).replace(/\s+/g, ' ').trim();
    if (t.length <= max) return t;
    return t.slice(0, Math.max(0, max - 3)).replace(/\s+\S*$/, '') + '...';
  }

  function splitSentences(text) {
    var clean = String(text === undefined || text === null ? '' : text);
    clean = clean.replace(/\[\[LESSON\]\][\s\S]*?\[\[\/LESSON\]\]/g, ' ');
    clean = clean.replace(/```[\s\S]*?```/g, ' ');
    clean = clean.replace(/\s+/g, ' ').trim();
    if (!clean) return [];
    var protectedText = clean
      .replace(/(\d)\.(\d)/g, '$1\u0001$2')
      .replace(/\b(e\.g|i\.e|etc|Mr|Mrs|Ms|Dr|vs|No)\./gi, '$1\u0001');
    var marked = protectedText.replace(/([.!?]+)(["')\]]*)\s+/g, '$1$2\u0002');
    var parts = marked.split('\u0002');
    var out = [];
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i].replace(/\u0001/g, '.').trim();
      if (p && !/^[\s\d.,:;!?()\-]+$/.test(p)) out.push(p);
    }
    return out;
  }

  function normSpeed(v) {
    if (v === undefined || v === null || v === '') return 1;
    var n = Number(v);
    if (!isFinite(n)) n = 1;
    return Math.max(0.5, Math.min(2, Math.round(n * 100) / 100));
  }

  function canRecognize() {
    try { return !!(window.SpeechRecognition || window.webkitSpeechRecognition); } catch (e) { return false; }
  }

  function canCloudRecord() {
    try {
      return !!(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === 'function'
        && window.MediaRecorder && getZL());
    } catch (e) { return false; }
  }

  function blobToBase64(blob) {
    return new Promise(function (resolve, reject) {
      try {
        var fr = new FileReader();
        fr.onload = function () {
          var raw = String(fr.result || '');
          var idx = raw.indexOf(',');
          resolve(idx >= 0 ? raw.slice(idx + 1) : raw);
        };
        fr.onerror = function () { reject(new Error('Could not read the recording.')); };
        fr.readAsDataURL(blob);
      } catch (e) { reject(e); }
    });
  }

  /* On-device recorder: records with MediaRecorder and transcribes locally with
     TinyASR WebAssembly in the browser (server fallback only without WASM support). */
  function startCloudRec(opts) {
    opts = opts || {};
    if (!canCloudRecord()) return null;
    var state = {
      active: false, cancelled: false, pendingStop: false, started: false,
      media: null, rec: null, chunks: [], mime: 'audio/webm'
    };
    function stopTracks() {
      try { if (state.media) state.media.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
      state.media = null;
    }
    function fail(err) {
      state.active = false;
      stopTracks();
      if (!state.cancelled && typeof opts.onError === 'function') {
        try { opts.onError(err || new Error('recording failed')); } catch (e) {}
      }
    }
    state.cancel = function () {
      state.cancelled = true;
      state.active = false;
      try { if (state.rec && state.rec.state && state.rec.state !== 'inactive') state.rec.stop(); } catch (e) {}
      stopTracks();
    };
    state.stop = function () {
      state.pendingStop = true;
      if (!state.active && !state.rec) return;
      try {
        if (state.rec && state.rec.state && state.rec.state !== 'inactive') state.rec.stop();
        else if (state.rec) { /* still starting */ }
      } catch (e) { fail(e); }
    };
    navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
      .then(function (media) {
        if (state.cancelled) { try { media.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {} return; }
        state.media = media;
        if (typeof opts.onReady === 'function') { try { opts.onReady(); } catch (e) {} }
        var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
        var mime = '';
        try {
          for (var i = 0; i < types.length; i++) {
            if (window.MediaRecorder.isTypeSupported && window.MediaRecorder.isTypeSupported(types[i])) { mime = types[i]; break; }
          }
        } catch (e) { mime = ''; }
        var rec;
        try { rec = mime ? new MediaRecorder(media, { mimeType: mime }) : new MediaRecorder(media); }
        catch (e) { fail(e); return; }
        state.rec = rec;
        state.mime = (rec.mimeType || mime || 'audio/webm').split(';')[0] || 'audio/webm';
        state.active = true;
        rec.ondataavailable = function (ev) { if (ev.data && ev.data.size) state.chunks.push(ev.data); };
        rec.onerror = function (ev) { fail(ev && ev.error); };
        rec.onstop = function () {
          var wasCancelled = state.cancelled;
          state.active = false;
          if (typeof opts.onStop === 'function') { try { opts.onStop(); } catch (e) {} }
          stopTracks();
          if (wasCancelled) return;
          var blob = new Blob(state.chunks, { type: state.mime });
          if (blob.size < 700) { fail(new Error('Recording was too short.')); return; }
          var lang = opts.lang || evidenceLang();
          var complete = function (d) {
            if (state.cancelled || !d) return;
            if (d.ok === false) { fail(new Error(d.error || 'Voice transcription is unavailable.')); return; }
            var text = String(d.text || '').replace(/\s+/g, ' ').trim();
            if (!text) { fail(new Error('No words captured.')); return; }
            if (typeof opts.onDone === 'function') { try { opts.onDone(text, d); } catch (e) {} }
          };
          if (window.ZivoTinyASR && ZivoTinyASR.supported()) {
            ZivoTinyASR.transcribeBlob(blob, lang).then(complete).catch(function (err) {
              if (state.cancelled) return;
              fail(err);
            });
          } else {
            blobToBase64(blob).then(function (b64) {
              if (state.cancelled) return;
              return vapi('transcribe', { audio_b64: b64, mime: state.mime, language: lang });
            }).then(complete).catch(function (err) { fail(err); });
          }
        };
        try { rec.start(250); state.started = true; } catch (e) { fail(e); return; }
        if (state.pendingStop) { try { rec.stop(); } catch (e) { fail(e); } }
      })
      .catch(function (err) { fail(err); });
    return state;
  }

  function evidenceLang() {
    var zl = getZL();
    var prefs = (zl && (zl.prefs || (zl.state && zl.state.prefs))) || {};
    var lang = prefs.tts_lang || '';
    if (!lang) return 'en-US';
    lang = String(lang).toLowerCase();
    if (lang.indexOf('hi') === 0) return 'hi-IN';
    if (lang.indexOf('en-gb') === 0) return 'en-GB';
    if (lang.indexOf('en-in') === 0) return 'en-IN';
    if (lang.indexOf('en') === 0) return 'en-US';
    return String(prefs.tts_lang);
  }

  function normHeard(s) {
    return String(s === undefined || s === null ? '' : s).toLowerCase().replace(/[^a-z0-9\s']/g, ' ').replace(/\s+/g, ' ').trim();
  }

  function wordsOf(text) {
    var t = String(text === undefined || text === null ? '' : text).toLowerCase();
    try {
      var m = t.match(/[a-z0-9']+/g);
      if (m) return m.filter(function (w) { return w.replace(/'/g, '').length > 0; });
    } catch (e) {}
    return t.split(/\s+/).filter(Boolean);
  }

  function wordKey(w) {
    return String(w || '').toLowerCase().replace(/^'+|'+$/g, '');
  }

  function escapeRegExp(s) {
    return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  // ---------------------------------------------------------------------------
  // TTS helpers: prefer ZivoLearning.speak, fall back to ZivoEta.ttsAsync
  // ---------------------------------------------------------------------------
  var ttsAudio = null;
  var directToken = 0;
  var directPending = null;

  function getTtsAudio() {
    if (!ttsAudio && typeof Audio !== 'undefined') {
      ttsAudio = new Audio();
      ttsAudio.preload = 'auto';
    }
    return ttsAudio;
  }

  function effectiveVolume() {
    return V.whisper ? 0.65 : 1;
  }

  function stopTtsAudio() {
    directToken++;
    var a = ttsAudio;
    if (a) {
      try { a.onended = null; a.onerror = null; a.pause(); } catch (e) {}
    }
    if (directPending) {
      var p = directPending;
      directPending = null;
      try { p(false); } catch (e) {}
    }
  }

  function speechSynthPlay(text, opts) {
    return new Promise(function (resolve) {
      try {
        if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined') { resolve(false); return; }
        window.speechSynthesis.cancel();
        var u = new SpeechSynthesisUtterance(String(text));
        u.rate = Math.max(0.5, Math.min(2, normSpeed(opts && opts.speed)));
        u.volume = effectiveVolume();
        var done = false;
        var finish = function (v) { if (done) return; done = true; resolve(v); };
        u.onend = function () { finish(true); };
        u.onerror = function () { finish(false); };
        window.speechSynthesis.speak(u);
      } catch (e) { resolve(false); }
    });
  }

  function estimatedMs(text, speed) {
    var wc = String(text || '').trim().split(/\s+/).filter(Boolean).length;
    var sp = normSpeed(speed);
    return Math.max(1100, Math.round((wc / (165 * sp)) * 60000) + 450);
  }

  function playDirectTts(text, opts) {
    opts = opts || {};
    var clean = String(text === undefined || text === null ? '' : text).trim();
    if (!clean) return Promise.resolve(false);
    var token = ++directToken;
    if (directPending) {
      var prev = directPending;
      directPending = null;
      try { prev(false); } catch (e) {}
    }
    var payload = { text: clean.slice(0, 6000), speed: normSpeed(opts.speed) };
    if (opts.voice) payload.voice = opts.voice;
    if (opts.language) payload.language = opts.language;
    return window.ZivoEta.ttsAsync(payload).then(function (res) {
      return res && res.ok ? res.data : null;
    }).then(function (d) {
      if (token !== directToken) return false;
      if (d && d.ok && d.audio_b64) {
        var a = getTtsAudio();
        if (!a) return speechSynthPlay(clean, opts);
        return new Promise(function (resolve) {
          var done = false;
          var finish = function (v) {
            if (done) return;
            done = true;
            a.onended = null;
            a.onerror = null;
            if (token === directToken) {
              if (directPending === finishBound) directPending = null;
            }
            resolve(v);
          };
          var finishBound = finish;
          directPending = finishBound;
          a.onended = function () { finish(true); };
          a.onerror = function () { finish(false); };
          try { a.volume = effectiveVolume(); } catch (e) {}
          a.src = 'data:audio/wav;base64,' + d.audio_b64;
          try { a.currentTime = 0; } catch (e) {}
          try {
            var clientRate = d.client ? normSpeed(opts.speed) : 1;
            a.preservesPitch = true; a.webkitPreservesPitch = true;
            a.defaultPlaybackRate = clientRate; a.playbackRate = clientRate;
          } catch (e) {}
          var p = a.play();
          if (p && typeof p.then === 'function') p.catch(function () { finish(false); });
        });
      }
      return speechSynthPlay(clean, opts);
    }, function () {
      if (token !== directToken) return false;
      return speechSynthPlay(clean, opts);
    });
  }

  function speakText(text, opts) {
    opts = opts || {};
    var clean = String(text === undefined || text === null ? '' : text).trim();
    if (!clean) return Promise.resolve(false);
    var zl = getZL();
    if (zl && typeof zl.speak === 'function') {
      try {
        var payload = {};
        if (opts.speed !== undefined && opts.speed !== null) payload.speed = normSpeed(opts.speed);
        if (opts.voice) payload.voice = opts.voice;
        if (opts.lang || opts.language) payload.lang = opts.lang || opts.language;
        var t0 = Date.now();
        var est = estimatedMs(clean, opts.speed);
        var ret = zl.speak(clean, payload);
        if (ret && typeof ret.then === 'function') {
          return ret.then(function (val) {
            if (val === false) return false;
            var elapsed = Date.now() - t0;
            // Some TTS wrappers resolve when playback starts. Hold the sequence
            // for an estimated line duration when resolution is near instant.
            if (elapsed < 280 && est > 900) return sleep(est).then(function () { return true; });
            return true;
          }, function () {
            return false;
          });
        }
        return sleep(est).then(function () { return true; });
      } catch (e) {}
    }
    return playDirectTts(clean, opts);
  }

  function stopAllSpeech() {
    var zl = getZL();
    if (zl && typeof zl.stopSpeak === 'function') {
      try { zl.stopSpeak(); } catch (e) {}
    }
    stopTtsAudio();
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
  }

  // ---------------------------------------------------------------------------
  // Modal helper: ZivoLearning.openModal when present, guarded fallback otherwise
  // ---------------------------------------------------------------------------
  function openVoiceModal(opts) {
    opts = opts || {};
    try { syncPrefsFromCore(); } catch (e) {}
    try { if (Strip.active) stripCancelForModal(); } catch (e) {}
    try { stopActiveWalkthrough(); } catch (e) {}
    try { stopAllSpeech(); } catch (e) {}
    var userOnClose = opts.onClose;
    var closedOnce = false;
    var wrapped = {};
    for (var k in opts) {
      if (Object.prototype.hasOwnProperty.call(opts, k)) wrapped[k] = opts[k];
    }
    wrapped.onClose = function () {
      if (closedOnce) return;
      closedOnce = true;
      if (typeof userOnClose === 'function') {
        try { userOnClose(); } catch (e) {}
      }
    };
    var zl = getZL();
    var m = null;
    if (zl && typeof zl.openModal === 'function') {
      try {
        var zm = zl.openModal(wrapped);
        if (zm && zm.overlay && zm.body) m = zm;
      } catch (e) { m = null; }
    }
    if (!m) m = fallbackModal(wrapped);
    // Guard cleanup even if the host modal does not invoke onClose on Escape.
    if (m && typeof m.close === 'function' && !m.__zlvCloseWrapped) {
      var origClose = m.close;
      m.__zlvCloseWrapped = true;
      m.close = function () {
        var r;
        try { r = origClose.apply(m, arguments); } catch (e) {}
        wrapped.onClose();
        return r;
      };
    }
    if (m && m.overlay && typeof MutationObserver !== 'undefined') {
      try {
        var host = m.overlay.parentNode;
        if (host) {
          var obs = new MutationObserver(function () {
            if (!m.overlay.isConnected) {
              try { obs.disconnect(); } catch (e) {}
              wrapped.onClose();
            }
          });
          obs.observe(host, { childList: true });
        }
      } catch (e) {}
    }
    return m;
  }

  function fallbackModal(opts) {
    var overlay = ce('div', 'zl-lv-overlay');
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    var card = ce('div', 'zl-lv-modal' + (opts.wide ? ' is-wide' : ''));
    var head = ce('div', 'zl-lv-modal-head');
    var titles = ce('div', 'zl-lv-modal-titles');
    if (opts.kicker) titles.appendChild(ce('div', 'zl-lv-kicker', opts.kicker));
    var titleEl = ce('h2', 'zl-lv-title', opts.title || 'Voice tool');
    V.modalSeq++;
    titleEl.id = 'zlVoiceModalTitle' + V.modalSeq;
    card.setAttribute('aria-labelledby', titleEl.id);
    titles.appendChild(titleEl);
    var closeBtn = mkBtn('Close', 'zl-lv-close', 'Close dialog', function () { close(); });
    head.appendChild(titles);
    head.appendChild(closeBtn);
    var body = ce('div', 'zl-lv-modal-body');
    if (opts.body) {
      if (opts.body.nodeType === 1 || opts.body.nodeType === 11) body.appendChild(opts.body);
      else if (typeof opts.body === 'string') body.textContent = opts.body;
    }
    card.appendChild(head);
    card.appendChild(body);
    overlay.appendChild(card);
    var closed = false;
    function close() {
      if (closed) return;
      closed = true;
      try { overlay.remove(); } catch (e) {}
      try { document.removeEventListener('keydown', onKey, true); } catch (e) {}
      if (typeof opts.onClose === 'function') {
        try { opts.onClose(); } catch (e) {}
      }
    }
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key === 'Tab') {
        var found = card.querySelectorAll('button, [href], input, textarea, select, [tabindex]:not([tabindex="-1"])');
        var list = [];
        for (var i = 0; i < found.length; i++) {
          if (!found[i].disabled && found[i].offsetParent !== null) list.push(found[i]);
        }
        if (!list.length) return;
        var first = list[0], last = list[list.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    }
    overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
    document.addEventListener('keydown', onKey, true);
    document.body.appendChild(overlay);
    setTimeout(function () { try { (body.querySelector('textarea, input, button') || closeBtn).focus(); } catch (e) {} }, 30);
    return { overlay: overlay, card: card, body: body, close: close };
  }

  function buildRing(cls) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 40 40');
    svg.setAttribute('aria-hidden', 'true');
    if (cls) svg.setAttribute('class', cls);
    var track = document.createElementNS(ns, 'circle');
    track.setAttribute('class', 'zl-ring-track');
    track.setAttribute('cx', '20');
    track.setAttribute('cy', '20');
    track.setAttribute('r', '15.9');
    var fill = document.createElementNS(ns, 'circle');
    fill.setAttribute('class', 'zl-ring-fill');
    fill.setAttribute('cx', '20');
    fill.setAttribute('cy', '20');
    fill.setAttribute('r', '15.9');
    fill.setAttribute('stroke-dasharray', '100');
    fill.setAttribute('stroke-dashoffset', '100');
    fill.setAttribute('transform', 'rotate(-90 20 20)');
    svg.appendChild(track);
    svg.appendChild(fill);
    return svg;
  }

  function setRing(svg, progress) {
    if (!svg) return;
    var fill = svg.querySelector('.zl-ring-fill');
    if (!fill) return;
    var p = Math.max(0, Math.min(1, Number(progress) || 0));
    fill.setAttribute('stroke-dashoffset', String(Math.round(100 - 100 * p)));
  }

  // ---------------------------------------------------------------------------
  // Composer mount: wait slot + speech strip + compact voice bar
  // ---------------------------------------------------------------------------
  function menuAction(label, hint, fn) {
    var b = ce('button', 'zl-voice-menu-item');
    b.type = 'button';
    var l = ce('span', 'zl-voice-menu-label', label);
    var h = ce('span', 'zl-voice-menu-hint', hint);
    b.appendChild(l);
    b.appendChild(h);
    b.addEventListener('click', function () { closeVoiceMenu(false); fn(); });
    return b;
  }

  function menuToggle(label, hint, fn) {
    var b = ce('button', 'zl-voice-menu-item');
    b.type = 'button';
    b.setAttribute('aria-pressed', 'false');
    var l = ce('span', 'zl-voice-menu-label', label);
    var h = ce('span', 'zl-voice-menu-hint', hint);
    b.appendChild(l);
    b.appendChild(h);
    b._hintEl = h;
    b.addEventListener('click', function () { fn(); });
    return b;
  }

  function ensureMount() {
    var wrap = document.querySelector('.composer-wrap');
    if (!wrap) return null;
    if (V.el.mount && V.el.mount.isConnected && wrap.contains(V.el.mount)) {
      syncMountVisibility();
      return V.el.mount;
    }
    var stale = document.getElementById('zlVoiceMount');
    if (stale) stale.remove();

    var mount = ce('div', 'zl-voice-mount');
    mount.id = 'zlVoiceMount';

    // Wait-time / think-aloud slot
    var waitSlot = ce('div', 'zl-wait-slot');
    waitSlot.hidden = true;
    waitSlot.setAttribute('role', 'region');
    waitSlot.setAttribute('aria-label', 'Your turn - think aloud');
    var waitRing = buildRing('zl-wait-ring');
    var waitText = ce('div', 'zl-wait-text');
    var waitKicker = ce('div', 'zl-wait-kicker', 'Your turn - think aloud');
    var waitMsg = ce('div', 'zl-wait-msg', "I'm listening, take your time.");
    var waitHint = ce('div', 'zl-wait-hint');
    waitHint.hidden = true;
    waitText.appendChild(waitKicker);
    waitText.appendChild(waitMsg);
    waitText.appendChild(waitHint);
    var waitActions = ce('div', 'zl-wait-actions');
    var waitHintBtn = mkBtn('Hint', 'zl-wait-btn', 'Give me a small hint', function () { Wait.hint(); });
    var waitReadyBtn = mkBtn("I'm ready", 'zl-wait-btn zl-wait-primary', 'I am ready to answer', function () { Wait.ready(); });
    waitActions.appendChild(waitHintBtn);
    waitActions.appendChild(waitReadyBtn);
    waitSlot.appendChild(waitRing);
    waitSlot.appendChild(waitText);
    waitSlot.appendChild(waitActions);

    // Steerable speech strip
    var stripWrap = ce('div', 'zl-speech-strip');
    stripWrap.hidden = true;
    stripWrap.setAttribute('role', 'region');
    stripWrap.setAttribute('aria-label', 'Speech controls');
    var stripHead = ce('div', 'zl-strip-head');
    var stripDot = ce('span', 'zl-strip-dot');
    stripDot.setAttribute('aria-hidden', 'true');
    var stripKicker = ce('span', 'zl-strip-kicker', 'Speaking');
    var stripNow = ce('span', 'zl-strip-now');
    stripHead.appendChild(stripDot);
    stripHead.appendChild(stripKicker);
    stripHead.appendChild(stripNow);
    var stripActions = ce('div', 'zl-strip-actions');
    var slowerBtn = mkBtn('Slower', 'zl-strip-btn', 'Replay this idea slower at 0.75x', function () { stripSlower(); });
    var backBtn = mkBtn('Back one idea', 'zl-strip-btn', 'Replay the previous idea', function () { stripBack(); });
    var exampleBtn = mkBtn('Example', 'zl-strip-btn', 'Pause and ask for a quick concrete example', function () { stripExample(); });
    var pauseBtn = mkBtn('Pause', 'zl-strip-btn zl-strip-pause', 'Pause Zivo speech', function () { stripPauseToggle(); });
    var moonBtn = mkBtn('Moon', 'zl-strip-btn zl-whisper-btn', 'Whisper Class: quiet learning mode', function () { toggleWhisper(); });
    moonBtn.setAttribute('aria-pressed', 'false');
    var endBtn = mkBtn('End', 'zl-strip-btn zl-strip-end', 'End Zivo speech', function () { stripStop(); });
    var retryMicBtn = mkBtn('Retry mic', 'zl-strip-btn zl-strip-mic-retry', 'Try spoken commands again', function () {
      if (!Strip.active) return;
      Strip.recBlocked = false; Strip.recExhausted = false; Strip.recFailures = 0;
      if (retryMicBtn) retryMicBtn.hidden = true;
      setStripStatus('Listening for spoken commands again.');
      startBargeIn(Strip.active, { resetBlocked: true, resetFailures: true });
      updateBargeNotice();
    });
    retryMicBtn.hidden = true;
    stripActions.appendChild(slowerBtn);
    stripActions.appendChild(backBtn);
    stripActions.appendChild(exampleBtn);
    stripActions.appendChild(pauseBtn);
    stripActions.appendChild(moonBtn);
    stripActions.appendChild(retryMicBtn);
    stripActions.appendChild(endBtn);
    var stripStatus = ce('div', 'zl-strip-status');
    stripStatus.setAttribute('role', 'status');
    stripStatus.setAttribute('aria-live', 'polite');
    stripWrap.appendChild(stripHead);
    stripWrap.appendChild(stripActions);
    stripWrap.appendChild(stripStatus);

    // Compact voice bar with Voice tools popover
    var bar = ce('div', 'zl-voice-bar');
    var whisperQuick = mkBtn('Whisper', 'zl-voice-bar-btn zl-whisper-btn', 'Whisper Class: quiet learning mode', function () { toggleWhisper(); });
    whisperQuick.setAttribute('aria-pressed', 'false');
    var menuBtn = mkBtn('Voice tools', 'zl-voice-bar-btn zl-voice-menu-btn', 'Open voice learning tools', function () { toggleVoiceMenu(); });
    menuBtn.setAttribute('aria-haspopup', 'true');
    menuBtn.setAttribute('aria-expanded', 'false');
    menuBtn.setAttribute('aria-controls', 'zlVoiceMenu');
    var menu = ce('div', 'zl-voice-menu');
    menu.id = 'zlVoiceMenu';
    menu.hidden = true;
    menu.setAttribute('role', 'group');
    menu.setAttribute('aria-label', 'Voice tools');
    var menuHead = ce('div', 'zl-voice-menu-head');
    menuHead.appendChild(ce('span', 'zl-voice-menu-title', 'Voice tools'));
    var menuClose = mkBtn('Close', 'zl-voice-menu-close', 'Close voice tools', function () { closeVoiceMenu(true); });
    menuHead.appendChild(menuClose);
    menu.appendChild(menuHead);
    menu.appendChild(menuAction('Shadow Coach (Echo Arm)', 'Record a line and hear the gap.', function () { openShadowCoach(); }));
    menu.appendChild(menuAction('Walk and Recall', 'Hands-free audio flashcards.', function () { openWalkRecall(); }));
    menu.appendChild(menuAction('Two-Host Recap', 'Turn this chat into a mini podcast.', function () { openRecap(); }));
    menu.appendChild(menuAction('Say-It Exam', 'Timed speaking mock with a Fluency X-Ray.', function () { openSayExam(); }));
    menu.appendChild(menuAction('Jot a thought', 'Clean up a half-baked voice memo.', function () { openJot(); }));
    var thinkToggle = menuToggle('Think-aloud wait-time', 'Hold 10s of silence after questions until Hint or Ready.', function () { setThink(!V.think); });
    var whisperToggle = menuToggle('Whisper Class', 'Hushed audio, quiet cues and a dim screen.', function () { toggleWhisper(); });
    menu.appendChild(thinkToggle);
    menu.appendChild(whisperToggle);
    menu.appendChild(menuAction('Walk me through the diagram', 'Play a diagram narration step by step.', function () { walkLatestDiagram(); }));
    bar.appendChild(whisperQuick);
    bar.appendChild(menuBtn);
    bar.appendChild(menu);

    mount.appendChild(waitSlot);
    mount.appendChild(stripWrap);
    // The compact Whisper / Voice tools bar is intentionally not mounted above
    // the composer; the same actions stay available from the Tools menu/APIs.
    bar.hidden = true;
    var composer = wrap.querySelector('.composer');
    if (composer) wrap.insertBefore(mount, composer);
    else wrap.appendChild(mount);

    V.el.mount = mount;
    V.el.wait = {
      slot: waitSlot, ring: waitRing, msg: waitMsg, kicker: waitKicker,
      hint: waitHint, hintBtn: waitHintBtn, readyBtn: waitReadyBtn
    };
    V.el.strip = {
      wrap: stripWrap, now: stripNow, status: stripStatus, pauseBtn: pauseBtn,
      kicker: stripKicker, dot: stripDot, retryMicBtn: retryMicBtn,
      slowerBtn: slowerBtn, backBtn: backBtn, exampleBtn: exampleBtn,
      moonBtn: moonBtn, endBtn: endBtn
    };
    V.el.bar = {
      wrap: bar, whisperQuick: whisperQuick, menuBtn: menuBtn, menu: menu,
      thinkToggle: thinkToggle, whisperToggle: whisperToggle
    };
    syncMountVisibility();
    updateWhisperUI();
    return mount;
  }

  function syncMountVisibility() {
    if (!V.el.mount) return;
    V.el.mount.dataset.tutor = isTutorPage() ? '1' : '0';
  }

  function closeVoiceMenu(refocus) {
    var bar = V.el.bar;
    if (!bar || !bar.menu || bar.menu.hidden) return;
    bar.menu.hidden = true;
    bar.menuBtn.setAttribute('aria-expanded', 'false');
    if (refocus) {
      try { bar.menuBtn.focus({ preventScroll: true }); } catch (e) { try { bar.menuBtn.focus(); } catch (e2) {} }
    }
  }

  function syncPrefsFromCore() {
    var zl = getZL();
    if (zl && zl.prefs && typeof zl.prefs === 'object') syncPrefsFromState(zl.prefs);
  }

  function toggleVoiceMenu() {
    var bar = V.el.bar;
    if (!bar || !bar.menu) return;
    if (!bar.menu.hidden) { closeVoiceMenu(true); return; }
    try { syncPrefsFromCore(); } catch (e) {}
    bar.menu.hidden = false;
    bar.menuBtn.setAttribute('aria-expanded', 'true');
    setTimeout(function () {
      try {
        var first = bar.menu.querySelector('button:not(.zl-voice-menu-close)');
        if (first) first.focus({ preventScroll: true });
      } catch (e) {}
    }, 20);
  }

  // ---------------------------------------------------------------------------
  // Whisper Class and Wait-Time / Think-Aloud preferences
  // ---------------------------------------------------------------------------
  function updateWhisperUI() {
    var on = !!V.whisper;
    if (V.el.strip && V.el.strip.moonBtn) {
      V.el.strip.moonBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      V.el.strip.moonBtn.textContent = on ? 'Moon on' : 'Moon';
    }
    if (V.el.bar && V.el.bar.whisperQuick) {
      V.el.bar.whisperQuick.setAttribute('aria-pressed', on ? 'true' : 'false');
      V.el.bar.whisperQuick.textContent = on ? 'Whisper on' : 'Whisper';
    }
    if (V.el.bar && V.el.bar.whisperToggle) {
      V.el.bar.whisperToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (V.el.bar.whisperToggle._hintEl) {
        V.el.bar.whisperToggle._hintEl.textContent = on ? 'On: hushed audio, quiet cues, dim screen.' : 'Hushed audio, quiet cues and a dim screen.';
      }
    }
    if (V.el.bar && V.el.bar.wrap) V.el.bar.wrap.classList.toggle('is-whisper', on);
  }

  function updateThinkUI() {
    var on = !!V.think;
    if (V.el.bar && V.el.bar.thinkToggle) {
      V.el.bar.thinkToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (V.el.bar.thinkToggle._hintEl) {
        V.el.bar.thinkToggle._hintEl.textContent = on ? 'On: hold 10s of silence after questions, then Hint or Ready.' : 'Hold 10s of silence after questions until Hint or Ready.';
      }
    }
  }

  function applyWhisperDom(on) {
    on = !!on;
    V.whisper = on;
    try {
      document.body.classList.toggle('zl-whisper', on);
      document.body.classList.toggle('mode-whisper', on);
    } catch (e) {}
    var a = appAudio();
    if (a) {
      try {
        if (on) {
          if (V.volumeBeforeWhisper === null) {
            V.volumeBeforeWhisper = (typeof a.volume === 'number') ? a.volume : 1;
          }
          a.volume = Math.min(0.65, (typeof a.volume === 'number') ? a.volume : 0.65);
        } else {
          a.volume = (V.volumeBeforeWhisper === null) ? 1 : V.volumeBeforeWhisper;
          V.volumeBeforeWhisper = null;
        }
      } catch (e) {}
    }
    if (ttsAudio) {
      try { ttsAudio.volume = effectiveVolume(); } catch (e) {}
    }
    updateWhisperUI();
  }

  function setWhisper(on, opts) {
    opts = opts || {};
    on = !!on;
    var changed = V.whisper !== on;
    applyWhisperDom(on);
    writeStore(LS_WHISPER, on);
    if (!opts.silent && changed) {
      vtoast(on ? 'Whisper Class on: hushed audio, quiet cues.' : 'Whisper Class off.');
    }
    var zl = getZL();
    if (on !== V.serverWhisper && zl && typeof zl.api === 'function' && opts.sync !== false) {
      V.serverWhisper = on;
      try { if (zl.prefs && typeof zl.prefs === 'object') zl.prefs.whisper_mode = on; } catch (e) {}
      vapi('prefs_set', { prefs: { whisper_mode: on } });
    }
  }

  function toggleWhisper() {
    setWhisper(!V.whisper);
  }

  function setThink(on, opts) {
    opts = opts || {};
    on = !!on;
    var changed = V.think !== on;
    V.think = on;
    writeStore(LS_THINK, on);
    try { document.body.classList.toggle('zl-think-on', on); } catch (e) {}
    updateThinkUI();
    if (!opts.silent && changed) {
      vtoast(on ? 'Wait-time on: I will hold silence after questions, then offer a hint.' : 'Wait-time off.');
    }
    var zl = getZL();
    if (on !== V.serverThink && zl && typeof zl.api === 'function' && opts.sync !== false) {
      V.serverThink = on;
      try { if (zl.prefs && typeof zl.prefs === 'object') zl.prefs.think_aloud = on; } catch (e) {}
      vapi('prefs_set', { prefs: { think_aloud: on } });
    }
    if (!on && !waitActive()) Wait.hide();
  }

  function toggleThink() {
    var next = !V.think;
    setThink(next);
    if (next && !isModalOpen()) {
      try {
        var row = lastAiRow();
        if (row && replyTextOf(row).indexOf('?') >= 0) Wait.trigger(row);
      } catch (e) {}
    }
  }

  function thinkActive() {
    if (V.think) return true;
    if (V.mode === 'socratic') return true;
    var zl = getZL();
    var mode = (zl && zl.state && zl.state.mode) ? String(zl.state.mode) : '';
    return mode === 'socratic';
  }

  function waitActive() {
    if (V.think) return true;
    var zl = getZL();
    var mode = (zl && zl.state && zl.state.mode) ? String(zl.state.mode) : V.mode;
    if (mode !== 'socratic') return false;
    // Socratic mode without the explicit think-aloud pref holds silence in voice
    // sessions only. Toggling Think-aloud on enables the slot everywhere.
    return appVoiceEnabled() || appVoiceMode() || V.serverThink === true;
  }

  function initPrefsLocal(hasServer) {
    var zl = getZL();
    var prefs = {};
    if (zl) prefs = (zl.state && zl.state.prefs) || zl.prefs || {};
    var storedW = readStore(LS_WHISPER);
    var storedT = readStore(LS_THINK);
    var serverW = (typeof prefs.whisper_mode === 'boolean') ? prefs.whisper_mode : false;
    var serverT = (typeof prefs.think_aloud === 'boolean') ? prefs.think_aloud : false;
    if (hasServer) {
      V.serverWhisper = serverW;
      V.serverThink = serverT;
      var w = (storedW === null) ? serverW : storedW;
      var t = (storedT === null) ? serverT : storedT;
      applyWhisperDom(w);
      writeStore(LS_WHISPER, w);
      V.think = t;
      writeStore(LS_THINK, t);
      try { document.body.classList.toggle('zl-think-on', t); } catch (e) {}
      updateThinkUI();
      if (V.attached) {
        if (storedW !== null && storedW !== serverW) {
          V.serverWhisper = w;
          try { if (zl.prefs) zl.prefs.whisper_mode = w; } catch (e) {}
          vapi('prefs_set', { prefs: { whisper_mode: w } });
        }
        if (storedT !== null && storedT !== serverT) {
          V.serverThink = t;
          try { if (zl.prefs) zl.prefs.think_aloud = t; } catch (e) {}
          vapi('prefs_set', { prefs: { think_aloud: t } });
        }
      }
    } else if (!V.prefsInit) {
      V.prefsInit = true;
      applyWhisperDom(storedW === true);
      V.think = (storedT === true);
      try { document.body.classList.toggle('zl-think-on', V.think); } catch (e) {}
      updateThinkUI();
    }
  }

  function syncPrefsFromState(prefs) {
    if (!prefs || typeof prefs !== 'object') return;
    if (typeof prefs.whisper_mode === 'boolean') {
      if (V.serverWhisper === null) {
        V.serverWhisper = prefs.whisper_mode;
        if (!V.prefsInit) applyWhisperDom(prefs.whisper_mode);
      } else if (prefs.whisper_mode !== V.serverWhisper) {
        V.serverWhisper = prefs.whisper_mode;
        applyWhisperDom(prefs.whisper_mode);
        writeStore(LS_WHISPER, prefs.whisper_mode);
      }
    }
    if (typeof prefs.think_aloud === 'boolean') {
      if (V.serverThink === null) {
        V.serverThink = prefs.think_aloud;
        if (!V.prefsInit) { V.think = prefs.think_aloud; updateThinkUI(); }
      } else if (prefs.think_aloud !== V.serverThink) {
        V.serverThink = prefs.think_aloud;
        V.think = prefs.think_aloud;
        writeStore(LS_THINK, prefs.think_aloud);
        updateThinkUI();
        if (!prefs.think_aloud && !waitActive()) Wait.hide();
      }
    }
  }

  function onLearningState(st) {
    if (!st || typeof st !== 'object') return;
    if (st.mode) V.mode = String(st.mode);
    if (st.prefs) syncPrefsFromState(st.prefs);
    else {
      var zl = getZL();
      if (zl && zl.prefs) syncPrefsFromState(zl.prefs);
    }
    syncMountVisibility();
  }

  // ---------------------------------------------------------------------------
  // Wait-Time / Think-Aloud slot
  // ---------------------------------------------------------------------------
  var Wait = {
    row: null,
    holding: false,
    offered: false,
    startedAt: 0,
    timer: 0,
    tick: 0,

    trigger: function (row) {
      ensureMount();
      if (!waitActive()) return;
      var dom = V.el.wait;
      if (!dom) return;
      Wait.hide();
      Wait.row = row || null;
      Wait.holding = true;
      Wait.offered = false;
      dom.slot.hidden = false;
      dom.msg.textContent = "I'm listening, take your time.";
      dom.msg.classList.remove('is-offer');
      dom.kicker.textContent = 'Your turn - think aloud';
      dom.hint.hidden = true;
      dom.hint.textContent = '';
      dom.hintBtn.classList.remove('is-nudge');
      dom.ring.classList.remove('is-done');
      Wait.startedAt = Date.now();
      setRing(dom.ring, 0);
      Wait.timer = setTimeout(function () { Wait.offer(); }, 10000);
      Wait.tick = setInterval(function () {
        if (!Wait.holding) return;
        var p = Math.min(1, (Date.now() - Wait.startedAt) / 10000);
        setRing(dom.ring, p);
        if (p >= 1) {
          if (Wait.tick) { clearInterval(Wait.tick); Wait.tick = 0; }
        }
      }, 250);
    },

    offer: function () {
      if (!Wait.holding) return;
      Wait.offered = true;
      Wait.timer = 0;
      setRing(V.el.wait.ring, 1);
      V.el.wait.msg.textContent = 'Take your time. Want a hint or to think aloud?';
      V.el.wait.msg.classList.add('is-offer');
      V.el.wait.ring.classList.add('is-done');
      V.el.wait.hintBtn.classList.add('is-nudge');
    },

    hide: function () {
      Wait.holding = false;
      Wait.offered = false;
      if (Wait.timer) { clearTimeout(Wait.timer); Wait.timer = 0; }
      if (Wait.tick) { clearInterval(Wait.tick); Wait.tick = 0; }
      if (V.el.wait) {
        V.el.wait.slot.hidden = true;
        V.el.wait.hint.hidden = true;
      }
      Wait.row = null;
    },

    hint: function () {
      var dom = V.el.wait;
      if (!dom || !Wait.holding) return;
      var mid = (Wait.row && Wait.row.dataset && Wait.row.dataset.messageId) ? Wait.row.dataset.messageId : '';
      dom.hint.hidden = false;
      dom.hint.textContent = 'Finding a small hint...';
      dom.hintBtn.disabled = true;
      vapi('hint_next', mid ? { message_id: mid } : {}).then(function (res) {
        dom.hintBtn.disabled = false;
        if (!Wait.holding || !V.el.wait) return;
        var rung = '';
        if (res && typeof res === 'object') {
          rung = String(res.rung || res.hint || res.text || res.message || '').trim();
        }
        if (!rung) {
          rung = 'Start with what you already know. Say the first thing you are sure about, in one sentence.';
        }
        dom.hint.textContent = rung;
        dom.hint.hidden = false;
        if (appVoiceEnabled() || appVoiceMode()) speakText('Hint. ' + truncateText(rung, 400), { speed: 0.95 });
      });
    },

    ready: function () {
      Wait.hide();
      var inp = document.getElementById('input');
      if (inp) {
        try { inp.focus({ preventScroll: true }); } catch (e) { try { inp.focus(); } catch (e2) {} }
      }
      vtoast('Your turn. Think it through, then say or type it.');
    },

    onReply: function (row, opts) {
      if (!row || row.nodeType !== 1) return;
      if (opts && (opts.history || opts.hydrated || opts.fromHistory || opts.hydrate)) return;
      if (Date.now() - V.attachedAt < 1500) return;
      if (!row.classList || !row.classList.contains('ai')) return;
      if (!waitActive()) return;
      var text = replyTextOf(row);
      if (!text || text.indexOf('?') < 0) return;
      if (row !== lastAiRow()) return;
      if (isModalOpen()) return;
      if (Wait.holding && Wait.row === row) return;
      // Wait briefly so a live voice reply can start speaking first. When speech
      // runs, Strip.afterSpeech starts the 10 second silence hold at speech end.
      setTimeout(function () {
        if (!waitActive() || isModalOpen()) return;
        if (Wait.holding && Wait.row === row) return;
        if (Strip.active || appStateName() === 'speaking') return;
        if (row !== lastAiRow()) return;
        Wait.trigger(row);
      }, 480);
    },

    afterSpeech: function (row) {
      if (!row || !waitActive()) return;
      if (isModalOpen()) return;
      var text = replyTextOf(row);
      if (!text || text.indexOf('?') < 0) return;
      // Restart the silence hold from the end of speech so the learner always
      // gets the full 10 seconds after the voice stops.
      Wait.trigger(row);
    }
  };

  // ---------------------------------------------------------------------------
  // Steerable Speech strip: wraps playAnswer
  // ---------------------------------------------------------------------------
  var Strip = {
    active: null,
    seq: 0,
    timer: 0,
    keyHandler: null,
    rec: null,
    recWanted: false,
    recBlocked: false,
    recExhausted: false,
    recFailures: 0,
    recTimer: 0,
    directPlaying: false,
    directSeq: 0,
    lastHeard: '',
    lastActedAt: 0,
    lastAction: ''
  };

  function waitForSpeechEnd(token) {
    var start = Date.now();
    var iv = setInterval(function () {
      var item = Strip.active;
      if (!item || item.token !== token) { clearInterval(iv); return; }
      var audio = appAudio();
      var playing = !!(audio && !audio.paused && !audio.ended);
      var speaking = appStateName() === 'speaking';
      if (Date.now() - start > 900 && !playing && !speaking) {
        clearInterval(iv);
        stripFinish(token);
      } else if (Date.now() - start > 900000) {
        clearInterval(iv);
        stripFinish(token);
      }
    }, 400);
  }

  function installPlayAnswerWrap() {
    if (window.__zlvPlayAnswerWrapped) return true;
    var orig = window.playAnswer;
    if (typeof orig !== 'function') return false;
    window.__zlvPlayAnswerWrapped = true;
    window.playAnswer = function (b64, reveal, baseSpeed, meta) {
      var willSpeak = false;
      try { willSpeak = !!(appVoiceEnabled() && appVoiceMode()) && (!!b64 || !!(meta && (meta.reply_text || (Array.isArray(meta.speech_segments) && meta.speech_segments.length)))); } catch (e) {}
      var result;
      try {
        result = orig.apply(this, arguments);
      } catch (e) {
        throw e;
      }
      var token = null;
      if (willSpeak) {
        try { token = stripBegin(b64, reveal, baseSpeed, meta); } catch (e) { token = null; }
      }
      if (!(result && typeof result.then === 'function')) {
        if (token !== null) { try { waitForSpeechEnd(token); } catch (e) {} }
        return result;
      }
      return result.then(function (v) {
        if (token !== null) { try { stripFinish(token); } catch (e) {} }
        return v;
      }, function (err) {
        if (token !== null) { try { stripFinish(token); } catch (e) {} }
        throw err;
      });
    };
    return true;
  }

  function findRowForMeta(meta) {
    try {
      var mid = (meta && meta.assistant_message_id) ? String(meta.assistant_message_id).replace(/[^0-9]/g, '') : '';
      if (mid) {
        var row = document.querySelector('#thread .msg.ai[data-message-id="' + mid + '"]');
        if (row) return row;
      }
    } catch (e) {}
    return lastAiRow();
  }

  function deriveSentences(meta, reveal) {
    if (meta && Array.isArray(meta.speech_segments) && meta.speech_segments.length) {
      var segs = [];
      for (var i = 0; i < meta.speech_segments.length; i++) {
        var seg = meta.speech_segments[i];
        if (seg && typeof seg.text === 'string' && seg.text.trim()) segs.push(seg.text);
      }
      if (segs.length) return splitSentences(segs.join(' '));
    }
    var row = findRowForMeta(meta);
    var text = row ? replyTextOf(row) : '';
    if (!text) {
      var tx = document.querySelector('#thread .msg.ai .ai-text');
      if (tx) text = String(tx.textContent || '');
    }
    return splitSentences(text);
  }

  function deriveFixedStarts(meta, sentences) {
    if (!meta || !meta.speech_timing || meta.speech_timing.schema !== 'zivo.speech') return null;
    var words = meta.speech_timing.words;
    if (!Array.isArray(words) || !words.length || !sentences.length) return null;
    var starts = [];
    var offset = 0;
    for (var i = 0; i < sentences.length; i++) {
      var count = Math.max(1, sentences[i].split(/\s+/).filter(Boolean).length);
      if (offset >= words.length) return null;
      var w = words[offset];
      var st = Number(w && w.start);
      if (!isFinite(st) || st < 0) return null;
      starts.push(Math.max(0, st));
      offset += count;
    }
    if (offset > words.length && words.length > 1) return null;
    return starts;
  }

  function stripStarts(item, audio) {
    if (item.starts && item.starts.length === item.sentences.length) return item.starts;
    var n = item.sentences.length;
    if (!n) return [];
    var dur = (audio && isFinite(audio.duration) && audio.duration > 0) ? audio.duration : 0;
    if (!dur) return [];
    var total = 0;
    for (var k = 0; k < n; k++) total += item.counts[k];
    if (!total) total = n;
    var cum = 0;
    var out = [];
    for (var i = 0; i < n; i++) {
      out.push(dur * cum / total);
      cum += item.counts[i];
    }
    return out;
  }

  function currentSentenceIndex(item) {
    var n = item.sentences.length;
    if (n <= 1) return 0;
    var audio = appAudio();
    var t = audio ? (Number(audio.currentTime) || 0) : 0;
    var starts = stripStarts(item, audio);
    if (starts.length === n) {
      var idx = 0;
      for (var i = 0; i < n; i++) {
        if (starts[i] <= t + 0.2) idx = i;
        else break;
      }
      return Math.max(0, Math.min(n - 1, idx));
    }
    return 0;
  }

  function setStripStatus(text) {
    if (!V.el.strip) return;
    V.el.strip.status.textContent = String(text || '');
  }

  function updateStripNow() {
    var item = Strip.active;
    if (!item || !V.el.strip) return;
    var sentence = '';
    if (item.sentences.length) {
      var idx = currentSentenceIndex(item);
      sentence = item.sentences[idx] || '';
    }
    V.el.strip.now.textContent = sentence ? truncateText(sentence, 92) : 'Use Pause, Example or End.';
  }

  function updateBargeNotice() {
    var dom = V.el.strip;
    if (!dom) return;
    var blocked = !!Strip.recBlocked;
    var exhausted = !!Strip.recExhausted;
    if (dom.retryMicBtn) dom.retryMicBtn.hidden = !(blocked || exhausted);
    if (blocked) {
      setStripStatus('Mic is blocked, so spoken commands are off. Use Pause, Back, Slower, Example and End. Press Retry mic to try again.');
    } else if (exhausted) {
      setStripStatus('Mic stopped after repeated tries. Press Retry mic to turn spoken commands back on.');
    }
    syncStripStateKicker();
  }

  function syncStripStateKicker() {
    var dom = V.el.strip;
    if (!dom || !dom.kicker) return;
    var audio = appAudio();
    var paused = !Strip.directPlaying && (!audio || audio.paused || audio.ended);
    var label = 'Speaking';
    if (Strip.directPlaying) label = 'Replaying';
    else if (Strip.recBlocked) label = 'Mic off';
    else if (paused) label = 'Paused';
    dom.kicker.textContent = label;
    if (dom.dot) {
      dom.dot.classList.toggle('is-still', paused || !!Strip.recBlocked);
      dom.dot.classList.toggle('is-blocked', !!Strip.recBlocked);
    }
  }

  function syncStripPauseLabel() {
    var dom = V.el.strip;
    if (!dom) return;
    var audio = appAudio();
    var paused = !audio || audio.paused || audio.ended;
    dom.pauseBtn.textContent = paused ? 'Resume' : 'Pause';
    dom.pauseBtn.setAttribute('aria-label', paused ? 'Resume Zivo speech' : 'Pause Zivo speech');
    dom.pauseBtn.setAttribute('aria-pressed', paused ? 'true' : 'false');
    syncStripStateKicker();
  }

  function updateStripButtons() {
    var item = Strip.active;
    var dom = V.el.strip;
    if (!item || !dom) return;
    var hasText = item.sentences.length > 0;
    dom.slowerBtn.disabled = !hasText;
    dom.backBtn.disabled = !hasText;
    dom.endBtn.disabled = false;
  }

  function stripBegin(b64, reveal, baseSpeed, meta) {
    ensureMount();
    if (!V.el.strip) return null;
    try { syncPrefsFromCore(); } catch (e) {}
    stripCleanup();
    var token = ++Strip.seq;
    var sentences = deriveSentences(meta, reveal);
    var counts = [];
    for (var i = 0; i < sentences.length; i++) {
      counts.push(Math.max(1, sentences[i].split(/\s+/).filter(Boolean).length));
    }
    var item = {
      token: token,
      meta: meta || null,
      sentences: sentences,
      counts: counts,
      starts: deriveFixedStarts(meta, sentences),
      row: findRowForMeta(meta),
      manualPaused: false,
      replayText: '',
      onAudio: null
    };
    Strip.active = item;
    Strip.lastHeard = '';
    Strip.lastActedAt = 0;
    Strip.lastAction = '';
    Strip.recBlocked = false;
    Strip.recExhausted = false;
    Strip.recFailures = 0;
    Strip.directPlaying = false;
    var dom = V.el.strip;
    dom.wrap.hidden = false;
    dom.wrap.classList.add('is-live');
    dom.status.textContent = '';
    updateStripButtons();
    syncStripPauseLabel();
    updateStripNow();
    item.onAudio = function (ev) {
      if (Strip.active !== item) return;
      var audio = appAudio();
      var type = ev && ev.type;
      if (type === 'pause' && audio && audio.paused && !audio.ended && !Strip.directPlaying) {
        item.manualPaused = true;
        stopBargeIn();
      } else if (type === 'play' && audio && !audio.paused && !Strip.directPlaying && item.manualPaused) {
        item.manualPaused = false;
        resumeBargeIn(item);
      }
      syncStripPauseLabel();
      updateStripNow();
    };
    var audio = appAudio();
    if (audio) {
      try {
        audio.addEventListener('play', item.onAudio);
        audio.addEventListener('pause', item.onAudio);
        audio.addEventListener('timeupdate', item.onAudio);
      } catch (e) {}
    }
    Strip.timer = setInterval(function () {
      if (Strip.active !== item) return;
      syncStripPauseLabel();
      updateStripNow();
    }, 350);
    Strip.keyHandler = function (e) { onStripKey(e, token); };
    document.addEventListener('keydown', Strip.keyHandler, false);
    startBargeIn(item, { resetBlocked: true, resetFailures: true });
    return token;
  }

  function stripCleanup() {
    var item = Strip.active;
    Strip.active = null;
    cancelStripDirect();
    if (Strip.timer) { clearInterval(Strip.timer); Strip.timer = 0; }
    if (Strip.keyHandler) {
      try { document.removeEventListener('keydown', Strip.keyHandler, false); } catch (e) {}
      Strip.keyHandler = null;
    }
    stopBargeIn();
    var audio = appAudio();
    if (item && item.onAudio && audio) {
      try {
        audio.removeEventListener('play', item.onAudio);
        audio.removeEventListener('pause', item.onAudio);
        audio.removeEventListener('timeupdate', item.onAudio);
      } catch (e) {}
    }
    if (V.el.strip) {
      V.el.strip.wrap.hidden = true;
      V.el.strip.wrap.classList.remove('is-live');
    }
  }

  function stripFinish(token) {
    var item = Strip.active;
    if (!item) return;
    if (token !== null && token !== undefined && item.token !== token) return;
    var row = item.row;
    stripCleanup();
    try { stopTtsAudio(); } catch (e) {}
    try { Wait.afterSpeech(row); } catch (e) {}
  }

  function stripStopPlayback() {
    if (typeof window.skipOngoingVoice === 'function') {
      try { window.skipOngoingVoice(); } catch (e) {}
    } else if (typeof window.stopSpokenPlayback === 'function') {
      try { window.stopSpokenPlayback(); } catch (e) {}
    } else {
      var audio = appAudio();
      if (audio) { try { audio.pause(); } catch (e) {} }
      stripCleanup();
    }
  }

  function stripCancelForModal() {
    if (!Strip.active) return;
    stopTtsAudio();
    stripCleanup();
    try {
      if (appStateName() === 'speaking' || (appAudio() && !appAudio().paused)) stripStopPlayback();
    } catch (e) {}
  }

  function stripStop() {
    stopTtsAudio();
    stripStopPlayback();
    if (Strip.active) stripFinish(Strip.active.token);
  }

  function clearBargeTimer() {
    if (Strip.recTimer) {
      try { clearTimeout(Strip.recTimer); } catch (e) {}
      Strip.recTimer = 0;
    }
  }

  function bargeRestartDelay(failures) {
    var n = Math.max(0, Number(failures) || 0);
    return Math.min(BARGE_RETRY_MAX_MS, BARGE_RETRY_BASE_MS * Math.pow(2, n));
  }

  function bargeCanRun(item) {
    return !!(item && Strip.active === item && Strip.recWanted && !Strip.recBlocked &&
      !Strip.recExhausted && !Strip.directPlaying && !item.manualPaused && canRecognize());
  }

  function scheduleBargeRestart(item) {
    if (!bargeCanRun(item)) return;
    if (Strip.recFailures >= BARGE_MAX_RESTARTS) {
      Strip.recExhausted = true;
      clearBargeTimer();
      updateBargeNotice();
      return;
    }
    var delay = bargeRestartDelay(Strip.recFailures);
    Strip.recFailures += 1;
    clearBargeTimer();
    Strip.recTimer = setTimeout(function () {
      Strip.recTimer = 0;
      if (bargeCanRun(item) && !Strip.rec) stripStartRec();
    }, delay);
  }

  function beginStripDirect() {
    Strip.directSeq = (Number(Strip.directSeq) || 0) + 1;
    Strip.directPlaying = true;
    stopBargeIn();
    return Strip.directSeq;
  }

  function endStripDirect(seq) {
    if (seq === Strip.directSeq) Strip.directPlaying = false;
  }

  function cancelStripDirect() {
    Strip.directSeq = (Number(Strip.directSeq) || 0) + 1;
    Strip.directPlaying = false;
  }

  function resumeBargeIn(item) {
    if (!item || Strip.active !== item) return;
    if (!canRecognize() || Strip.recBlocked || Strip.directPlaying || item.manualPaused) return;
    Strip.recExhausted = false;
    Strip.recFailures = 0;
    Strip.recWanted = true;
    clearBargeTimer();
    if (!Strip.rec) stripStartRec();
  }

  function activeAnswerHandle() {
    try {
      if (typeof activeAnswerPlay !== 'undefined' && activeAnswerPlay &&
          typeof activeAnswerPlay.pause === 'function' && typeof activeAnswerPlay.resume === 'function') {
        return activeAnswerPlay;
      }
    } catch (e) {}
    return null;
  }

  function stripPauseToggle(force) {
    var item = Strip.active;
    if (!item) return;
    var audio = appAudio();
    if (!audio) return;
    var wantPause = (force === true) ? true : ((force === false) ? false : !audio.paused);
    var active = activeAnswerHandle();
    if (wantPause) {
      cancelStripDirect();
      stopTtsAudio();
      if (active) { try { active.pause(); } catch (e) {} }
      else { try { audio.pause(); } catch (e) {} }
      item.manualPaused = true;
      stopBargeIn();
      setStripStatus('Paused. Press Resume to continue.');
    } else {
      cancelStripDirect();
      stopTtsAudio();
      item.manualPaused = false;
      var started = false;
      if (active) {
        try { active.resume(); started = true; } catch (e) {}
      } else {
        try {
          var p = audio.play();
          started = true;
          if (p && typeof p.catch === 'function') p.catch(function () {});
        } catch (e) {}
      }
      if (started) resumeBargeIn(item);
      setStripStatus('');
    }
    syncStripPauseLabel();
  }

  function stripReplayWithTts(item, idx, speed, label, okStatus, failStatus) {
    var audio = appAudio();
    var n = item.sentences.length;
    var target = Math.max(0, Math.min(n - 1, idx));
    var sentence = item.sentences[target] || '';
    var active = activeAnswerHandle();
    if (active) { try { active.pause(); } catch (e) {} }
    else { try { if (audio) audio.pause(); } catch (e) {} }
    var starts = stripStarts(item, audio);
    if (audio && starts[target] !== undefined && isFinite(starts[target])) {
      try { audio.currentTime = starts[target]; } catch (e) {}
    }
    stopTtsAudio();
    item.replayText = sentence;
    item.manualPaused = true;
    var directSeq = beginStripDirect();
    setStripStatus(label);
    var meta = item.meta || {};
    playDirectTts(sentence, { speed: speed, voice: meta.voice, language: meta.voice_language }).then(function (ok) {
      if (Strip.active !== item || directSeq !== Strip.directSeq) return;
      endStripDirect(directSeq);
      setStripStatus(ok ? okStatus : failStatus);
      syncStripPauseLabel();
    }, function () {
      if (Strip.active !== item || directSeq !== Strip.directSeq) return;
      endStripDirect(directSeq);
      setStripStatus(failStatus);
      syncStripPauseLabel();
    });
    syncStripPauseLabel();
  }

  function stripSlower() {
    var item = Strip.active;
    if (!item) return;
    if (!item.sentences.length) { setStripStatus('Slower replay needs the reply text.'); return; }
    var idx = currentSentenceIndex(item);
    stripReplayWithTts(item, idx, 0.75, 'Replaying this idea slower (0.75x)...', 'Paused. Press Resume to continue.', 'Could not play the slower replay.');
  }

  function stripBack() {
    var item = Strip.active;
    if (!item) return;
    if (!item.sentences.length) { setStripStatus('Back replay needs the reply text.'); return; }
    var idx = currentSentenceIndex(item);
    var target = Math.max(0, idx - 1);
    stripReplayWithTts(item, target, 0.95, target === idx ? 'Replaying this idea...' : 'Going back one idea...', 'Paused. Press Resume to continue.', 'Could not replay that idea.');
  }

  function stripNext() {
    var item = Strip.active;
    if (!item) return;
    var audio = appAudio();
    var n = item.sentences.length;
    if (!n) { stripPauseToggle(false); return; }
    var idx = currentSentenceIndex(item);
    var target = Math.min(n - 1, idx + 1);
    var starts = stripStarts(item, audio);
    cancelStripDirect();
    stopTtsAudio();
    var active = activeAnswerHandle();
    if (audio && starts[target] !== undefined && isFinite(starts[target])) {
      try { audio.pause(); } catch (e) {}
      try { audio.currentTime = starts[target]; } catch (e) {}
      if (active) {
        try { active.resume(); } catch (e) {}
      } else {
        try {
          var p = audio.play();
          if (p && typeof p.catch === 'function') p.catch(function () {});
        } catch (e) {}
      }
      item.manualPaused = false;
      item.replayText = '';
      resumeBargeIn(item);
      setStripStatus('Jumped to the next idea.');
      syncStripPauseLabel();
      return;
    }
    if (active) { try { active.pause(); } catch (e) {} }
    else { try { if (audio) audio.pause(); } catch (e) {} }
    item.manualPaused = true;
    item.replayText = item.sentences[target] || '';
    var directSeq = beginStripDirect();
    setStripStatus('Playing the next idea...');
    var meta = item.meta || {};
    playDirectTts(item.sentences[target], { speed: 0.95, voice: meta.voice, language: meta.voice_language }).then(function (ok) {
      if (Strip.active !== item || directSeq !== Strip.directSeq) return;
      endStripDirect(directSeq);
      setStripStatus(ok ? 'Paused. Press Resume to continue.' : 'Could not reach the next idea.');
      syncStripPauseLabel();
    }, function () {
      if (Strip.active !== item || directSeq !== Strip.directSeq) return;
      endStripDirect(directSeq);
      setStripStatus('Could not reach the next idea.');
      syncStripPauseLabel();
    });
    syncStripPauseLabel();
  }

  function stripExample() {
    var audio = appAudio();
    var active = activeAnswerHandle();
    if (active) { try { active.pause(); } catch (e) {} }
    else if (audio) { try { audio.pause(); } catch (e) {} }
    if (Strip.keyHandler) {
      try { document.removeEventListener('keydown', Strip.keyHandler, false); } catch (e) {}
      Strip.keyHandler = null;
    }
    stripCleanup();
    stopTtsAudio();
    vask('Give me a quick concrete example of that.');
  }

  function normalizeHeardSpoken(raw) {
    return String(raw === undefined || raw === null ? '' : raw).toLowerCase().replace(/[.,!?;:"()]/g, ' ').replace(/\s+/g, ' ').trim();
  }

  function echoTokens(text) {
    var arr = [];
    try { arr = wordsOf(text) || []; } catch (e) { arr = []; }
    return arr.map(function (w) { return wordKey(w); }).filter(function (w) { return !!w; });
  }

  function echoSourceTokens(item) {
    var parts = [];
    if (item) {
      if (Array.isArray(item.sentences)) {
        for (var i = 0; i < item.sentences.length; i++) {
          if (item.sentences[i]) parts.push(String(item.sentences[i]));
        }
      }
      if (item.replayText) parts.push(String(item.replayText));
      try {
        var meta = item.meta || {};
        if (typeof meta.reply === 'string' && meta.reply) parts.push(meta.reply);
        if (Array.isArray(meta.speech_segments)) {
          for (var j = 0; j < meta.speech_segments.length; j++) {
            var segSeg = meta.speech_segments[j];
            if (segSeg && typeof segSeg.text === 'string') parts.push(segSeg.text);
          }
        }
      } catch (e) {}
      try {
        var rowText = replyTextOf(item.row);
        if (rowText) parts.push(String(rowText));
      } catch (e) {}
    }
    return echoTokens(parts.join(' '));
  }

  function sequenceInTokens(source, words) {
    if (!source || !words || !words.length || words.length > source.length) return false;
    for (var i = 0; i <= source.length - words.length; i++) {
      var ok = true;
      for (var j = 0; j < words.length; j++) {
        if (source[i + j] !== words[j]) { ok = false; break; }
      }
      if (ok) return true;
    }
    return false;
  }

  function isEchoOfCurrentReply(raw, item) {
    var text = normalizeHeardSpoken(raw);
    if (!text) return false;
    if (BARGE_COMMAND_ONLY_RE.test(text)) return false;
    var words = echoTokens(text);
    if (words.length < 2) return false;
    var source = echoSourceTokens(item);
    if (!source.length) return false;
    if (sequenceInTokens(source, words)) return true;
    if (words.length >= 3) {
      var counts = {};
      for (var i = 0; i < source.length; i++) counts[source[i]] = (counts[source[i]] || 0) + 1;
      var hit = 0;
      for (var j = 0; j < words.length; j++) {
        if (counts[words[j]] > 0) { hit += 1; counts[words[j]] -= 1; }
      }
      if (hit / words.length >= 0.7) return true;
    }
    return false;
  }

  function handleBargeUtterance(raw) {
    var item = Strip.active;
    if (!item) return;
    if (Strip.directPlaying || item.manualPaused) return;
    var text = normalizeHeardSpoken(raw);
    if (!text) return;
    var now = Date.now();
    if (text === Strip.lastHeard && now - Strip.lastActedAt < 2500) return;
    if (BACKCHANNEL_RE.test(text)) { Strip.lastHeard = text; return; }
    var action = '';
    if (/\b(stop|enough|cancel that|be quiet)\b/.test(text)) action = 'stop';
    else if (/\b(slower|slow down|more slowly|too fast)\b/.test(text)) action = 'slower';
    else if (/\b(go )?back( one)?( idea| sentence| step)?\b/.test(text)) action = 'back';
    else if (/\b(give (me )?an? )?example\b/.test(text)) action = 'example';
    else if (/\b(wait a (second|sec|secs|minute|moment)|wait|hold on|pause|hang on)\b/.test(text)) action = 'wait';
    if (!action) { Strip.lastHeard = text; return; }
    if (isEchoOfCurrentReply(text, item)) return;
    if (action === Strip.lastAction && now - Strip.lastActedAt < 1400) return;
    Strip.lastHeard = text;
    Strip.lastActedAt = now;
    Strip.lastAction = action;
    if (action === 'stop') stripStop();
    else if (action === 'slower') stripSlower();
    else if (action === 'back') stripBack();
    else if (action === 'example') stripExample();
    else if (action === 'wait') {
      var audio = appAudio();
      if (audio) stripPauseToggle(true);
      else {
        item.manualPaused = true;
        stopBargeIn();
        setStripStatus('Paused.');
      }
    }
  }

  function stripStartRec() {
    var item = Strip.active;
    if (!item || !bargeCanRun(item)) return;
    if (Strip.rec) return;
    var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) return;
    var rec = null;
    try {
      rec = new Rec();
      rec.continuous = true;
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      rec.lang = evidenceLang();
    } catch (e) {
      Strip.recBlocked = true;
      updateBargeNotice();
      return;
    }
    Strip.rec = rec;
    rec.onresult = function (ev) {
      if (Strip.active !== item || Strip.rec !== rec) return;
      if (Strip.directPlaying || item.manualPaused || !Strip.recWanted || Strip.recExhausted) return;
      var text = '';
      try {
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          if (ev.results[i] && ev.results[i][0]) text += ' ' + ev.results[i][0].transcript;
        }
      } catch (e) { return; }
      if (!text.trim()) return;
      if (!isEchoOfCurrentReply(text, item)) {
        Strip.recFailures = 0;
        Strip.recExhausted = false;
      }
      handleBargeUtterance(text);
    };
    rec.onerror = function (ev) {
      if (Strip.rec !== rec) return;
      var code = (ev && ev.error) ? String(ev.error) : '';
      if (code === 'not-allowed' || code === 'service-not-allowed' || code === 'audio-capture' || code === 'network') {
        Strip.recBlocked = true;
        clearBargeTimer();
        updateBargeNotice();
      }
    };
    rec.onend = function () {
      if (Strip.rec === rec) Strip.rec = null;
      if (Strip.active !== item) return;
      if (!bargeCanRun(item)) return;
      scheduleBargeRestart(item);
    };
    clearBargeTimer();
    try {
      rec.start();
    } catch (e) {
      if (Strip.rec === rec) Strip.rec = null;
      scheduleBargeRestart(item);
    }
    updateBargeNotice();
  }

  function startBargeIn(item, opts) {
    if (!canRecognize()) {
      if (V.el.strip) setStripStatus('Spoken commands are not supported in this browser. Use Pause, Back, Slower, Example and End.');
      return;
    }
    if (!item || Strip.active !== item) return;
    opts = opts || {};
    if (opts.resetBlocked) Strip.recBlocked = false;
    if (opts.resetBlocked || opts.resetFailures) {
      Strip.recExhausted = false;
      Strip.recFailures = 0;
    }
    if (Strip.recBlocked || Strip.recExhausted || Strip.directPlaying || item.manualPaused) { updateBargeNotice(); return; }
    Strip.recWanted = true;
    if (!Strip.rec && !Strip.recTimer) stripStartRec();
    updateBargeNotice();
  }

  function stopBargeIn() {
    Strip.recWanted = false;
    clearBargeTimer();
    var rec = Strip.rec;
    Strip.rec = null;
    if (!rec) return;
    try { rec.onresult = null; rec.onerror = null; rec.onend = null; } catch (e) {}
    try { rec.abort(); } catch (e) { try { rec.stop(); } catch (e2) {} }
  }

  function isEditableTarget(t) {
    if (!t || t.nodeType !== 1) return false;
    var tag = t.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (t.isContentEditable) return true;
    return false;
  }

  function onStripKey(e, token) {
    var item = Strip.active;
    if (!item || item.token !== token) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isModalOpen()) return;
    var key = e.key;
    if (key !== ' ' && key !== 'Spacebar' && key !== 'ArrowLeft' && key !== 'ArrowRight') return;
    var t = e.target;
    if (isEditableTarget(t)) return;
    if (t && t.closest && t.closest('[role="dialog"], .zl-lv-overlay, .zl-voice-menu')) return;
    if (key === ' ' || key === 'Spacebar') {
      if (t && t.closest && t.closest('button, a, [role="button"], [role="switch"]')) return;
    }
    if (e.repeat) { e.preventDefault(); return; }
    e.preventDefault();
    try { e.stopPropagation(); } catch (err) {}
    if (key === ' ' || key === 'Spacebar') stripPauseToggle();
    else if (key === 'ArrowLeft') stripBack();
    else if (key === 'ArrowRight') stripNext();
  }

  // ---------------------------------------------------------------------------
  // Echo Arm / Shadow Coach helpers and modal
  // ---------------------------------------------------------------------------
  function syllableSplit(word) {
    var w = String(word || '').replace(/[^A-Za-z']/g, '');
    if (w.length <= 3) return w ? [w] : [];
    var vowels = 'aeiouyAEIOUY';
    var parts = [];
    var cur = '';
    for (var i = 0; i < w.length; i++) {
      cur += w[i];
      var isV = vowels.indexOf(w[i]) >= 0;
      var next = w[i + 1] || '';
      var nextIsV = !!next && vowels.indexOf(next) >= 0;
      if (isV && next && !nextIsV) {
        var rest = w.slice(i + 1);
        if (/[aeiouy]/i.test(rest)) {
          var c1 = next;
          var c2 = w[i + 2] || '';
          var c2IsV = !!c2 && vowels.indexOf(c2) >= 0;
          if (c2 && !c2IsV) {
            cur += c1;
            i++;
          }
          if (cur) parts.push(cur);
          cur = '';
        }
      }
    }
    if (cur) parts.push(cur);
    return parts.length > 1 ? parts : [w];
  }

  function mouthHint(word) {
    var w = String(word || '').toLowerCase();
    if (/th/.test(w)) return 'Tongue tip lightly between the teeth, then push air softly.';
    if (/sh/.test(w)) return 'Push lips slightly forward and let the air hiss out wider.';
    if (/ch/.test(w)) return 'Stop the air with the tongue, then release it like a soft sneeze.';
    if (/ph|f/.test(w)) return 'Top teeth on lower lip, blow air gently.';
    if (/v/.test(w)) return 'Top teeth on lower lip, add voice and let it buzz.';
    if (/w/.test(w)) return 'Round your lips like a small O, then open quickly.';
    if (/r/.test(w)) return 'Curl the tongue up without touching the roof of the mouth.';
    if (/s/.test(w) && /z/.test(w)) return 'S is a thin hiss without voice; Z adds a gentle buzz.';
    if (/ng/.test(w)) return 'Let the back of the tongue rise and hum through the nose.';
    if (/l/.test(w)) return 'Tongue tip touches the ridge behind the top teeth.';
    return 'Say it slowly, one syllable at a time, and listen for each beat.';
  }

  function localShadowCompare(target, heard) {
    var tw = wordsOf(target);
    var hw = wordsOf(heard);
    var n = tw.length;
    var m = hw.length;
    var dp = [];
    for (var i = 0; i <= n; i++) {
      dp.push(new Array(m + 1));
      for (var j = 0; j <= m; j++) dp[i][j] = 0;
    }
    for (var a = n - 1; a >= 0; a--) {
      for (var b = m - 1; b >= 0; b--) {
        dp[a][b] = (wordKey(tw[a]) === wordKey(hw[b])) ? dp[a + 1][b + 1] + 1 : Math.max(dp[a + 1][b], dp[a][b + 1]);
      }
    }
    var rows = [];
    var x = 0, y = 0;
    while (x < n && y < m) {
      if (wordKey(tw[x]) === wordKey(hw[y])) {
        rows.push({ word: tw[x], ok: true, level: 'ok', hint: '' });
        x++; y++;
      } else if (dp[x + 1][y] >= dp[x][y + 1]) {
        rows.push({ word: tw[x], ok: false, level: 'miss', hint: 'Skipped or unclear' });
        x++;
      } else {
        y++;
      }
    }
    while (x < n) {
      rows.push({ word: tw[x], ok: false, level: 'miss', hint: 'Skipped or unclear' });
      x++;
    }
    var okCount = 0;
    for (var r = 0; r < rows.length; r++) if (rows[r].ok) okCount++;
    var accuracy = n ? Math.round(okCount / n * 100) : 0;
    var missed = [];
    var seen = {};
    for (var k = 0; k < rows.length; k++) {
      if (rows[k].ok) continue;
      var key = wordKey(rows[k].word);
      if (seen[key]) continue;
      seen[key] = 1;
      missed.push({ word: rows[k].word, syllables: syllableSplit(rows[k].word), mouth: mouthHint(rows[k].word), hint: '' });
    }
    var tip = accuracy >= 90 ? 'Very close. Say the line once more smoothly to lock it in.'
      : accuracy >= 70 ? 'Good base. Slow down on the highlighted words and link them in one breath.'
      : 'Listen to the line again, then say it in two short halves before the full line.';
    return { rows: rows, accuracy: accuracy, missed: missed, tip: tip };
  }

  function normalizeShadowResult(res, target, heard) {
    res = (res && typeof res === 'object') ? res : {};
    var rawRows = Array.isArray(res.words) ? res.words
      : (Array.isArray(res.diff) ? res.diff
        : (Array.isArray(res.rows) ? res.rows
          : (Array.isArray(res.compare) ? res.compare : null)));
    var rows = [];
    if (rawRows) {
      for (var i = 0; i < rawRows.length; i++) {
        var r = rawRows[i];
        if (!r) continue;
        if (typeof r === 'string') {
          rows.push({ word: r, ok: true, level: 'ok', hint: '' });
          continue;
        }
        var status = (r.ok !== undefined) ? r.ok : ((r.status !== undefined) ? r.status : r.match);
        var hint = String(r.hint || r.note || r.tip || '');
        var good = status === true || status === 'ok' || status === 'good' || status === 'correct';
        var close = !good && (status === 'close' || status === 'almost' || status === 'amber' || status === 'partial' || /almost|close|unclear|nearly/i.test(hint));
        var w = String(r.word || r.text || r.token || '');
        if (!w && !good) continue;
        rows.push({ word: w, ok: good, level: good ? 'ok' : (close ? 'close' : 'miss'), hint: hint });
      }
    }
    var local = null;
    if (!rows.length) {
      local = localShadowCompare(target, heard);
      rows = local.rows;
    }
    var okN = 0, closeN = 0;
    for (var k = 0; k < rows.length; k++) {
      if (rows[k].level === 'ok') okN++;
      else if (rows[k].level === 'close') closeN++;
    }
    var accuracy = (res.accuracy === null || res.accuracy === undefined) ? NaN : Number(res.accuracy);
    if (!isFinite(accuracy)) {
      accuracy = rows.length ? Math.round((okN + closeN * 0.5) / rows.length * 100) : (local ? local.accuracy : 0);
    } else if (accuracy > 0 && accuracy <= 1 && rows.length > 1 && accuracy !== Math.floor(accuracy)) {
      accuracy = accuracy * 100;
    }
    accuracy = Math.max(0, Math.min(100, Math.round(accuracy)));
    var missed = [];
    var rawMissed = Array.isArray(res.missed) ? res.missed : null;
    if (rawMissed && rawMissed.length) {
      for (var a = 0; a < rawMissed.length; a++) {
        var entry = rawMissed[a];
        if (!entry) continue;
        if (typeof entry === 'string') {
          missed.push({ word: entry, syllables: syllableSplit(entry), mouth: mouthHint(entry), hint: '' });
          continue;
        }
        var mw = String(entry.word || entry.text || entry.token || '');
        if (!mw) continue;
        var syl = entry.syllables;
        if (typeof syl === 'string') syl = syl.split(/[-\s]+/).filter(Boolean);
        if (!Array.isArray(syl) || !syl.length) syl = syllableSplit(mw);
        var mouth = String(entry.mouth || entry.mouth_hint || entry.tip || '') || mouthHint(mw);
        missed.push({
          word: mw,
          syllables: syl.map(function (s) { return String(s); }).filter(Boolean),
          mouth: mouth,
          hint: String(entry.hint || '')
        });
      }
    } else {
      var seen = {};
      for (var b = 0; b < rows.length; b++) {
        var row = rows[b];
        if (row.level === 'ok' || !row.word) continue;
        var key = wordKey(row.word);
        if (seen[key]) continue;
        seen[key] = 1;
        missed.push({ word: row.word, syllables: syllableSplit(row.word), mouth: mouthHint(row.word), hint: row.hint || '' });
      }
    }
    var tip = String(res.tip || res.advice || '').trim();
    if (!tip) {
      if (accuracy >= 90) tip = 'Very close. Say the line once more smoothly to lock it in.';
      else if (accuracy >= 70) tip = 'Good base. Slow down on the highlighted words and link them in one breath.';
      else tip = 'Listen to the line again, then say it in two short halves before the full line.';
    }
    return { rows: rows, accuracy: accuracy, missed: missed, tip: tip };
  }

  function drillMatches(word, heard) {
    var target = normHeard(word);
    var said = normHeard(heard);
    if (!target || !said) return false;
    if (said.indexOf(target) >= 0) return true;
    var syl = syllableSplit(word);
    if (syl.length <= 1) return false;
    var hit = 0;
    for (var i = 0; i < syl.length; i++) {
      var s = syl[i].toLowerCase();
      if (s && said.indexOf(s) >= 0) hit++;
    }
    return (hit / syl.length) >= 0.6;
  }

  function defaultTargetText() {
    var sel = '';
    try { sel = String(window.getSelection ? window.getSelection().toString() : '').trim(); } catch (e) {}
    if (sel && sel.length > 2 && sel.length < 400) return sel.replace(/\s+/g, ' ');
    var row = lastAiRow();
    var text = row ? replyTextOf(row) : '';
    if (text) {
      var sentences = splitSentences(text);
      if (sentences.length) return truncateText(sentences[0], 260);
    }
    var inp = document.getElementById('input');
    if (inp && inp.value.trim()) return truncateText(inp.value.trim(), 260);
    return 'Water moves up the stem through tiny tubes called xylem.';
  }

  function openShadowCoach(targetOverride) {
    var alive = true;
    var modal = null;
    var sr = null;
    var cloudRec = null;
    var listening = false;
    var token = 0;
    var speakSeq = 0;

    var panel = ce('div', 'zl-echo');
    panel.appendChild(ce('p', 'zl-lv-note', 'Listen or read the target line, then say it back. We compare word by word and drill the sounds that slipped.'));

    var targetLabel = ce('label', 'zl-lv-label', 'Target line');
    var targetId = 'zlEchoTarget' + (++V.modalSeq);
    targetLabel.setAttribute('for', targetId);
    var targetEl = ce('textarea', 'zl-lv-textarea');
    targetEl.id = targetId;
    targetEl.rows = 2;
    targetEl.spellcheck = false;
    targetEl.value = String(targetOverride || defaultTargetText());
    panel.appendChild(targetLabel);
    panel.appendChild(targetEl);

    var heardLabel = ce('label', 'zl-lv-label', 'What I said (or type what you said)');
    var heardId = 'zlEchoHeard' + (++V.modalSeq);
    heardLabel.setAttribute('for', heardId);
    var heardEl = ce('textarea', 'zl-lv-textarea');
    heardEl.id = heardId;
    heardEl.rows = 2;
    heardEl.spellcheck = false;
    heardEl.placeholder = 'Press record, or type the words you said.';
    panel.appendChild(heardLabel);
    panel.appendChild(heardEl);

    var controls = ce('div', 'zl-lv-actions');
    var recBtn = mkBtn('Record and say it back', 'zl-lv-btn-primary', 'Record your voice and compare it with the target line', function () { toggleRec(); });
    recBtn.setAttribute('aria-pressed', 'false');
    var compareBtn = mkBtn('Compare', 'zl-lv-btn', 'Compare what I said with the target line', function () { compareEcho(); });
    var resetBtn = mkBtn('Retry full line', 'zl-lv-btn-quiet', 'Clear what I said and try again', function () { resetEcho(false); });
    controls.appendChild(recBtn);
    controls.appendChild(compareBtn);
    controls.appendChild(resetBtn);
    panel.appendChild(controls);

    var recNote = ce('p', 'zl-lv-status', '');
    recNote.setAttribute('role', 'status');
    recNote.setAttribute('aria-live', 'polite');
    panel.appendChild(recNote);
    if (!canRecognize() && !canCloudRecord()) {
      recBtn.hidden = true;
      recNote.textContent = 'Speech and microphone recording are not available in this browser. Type what you said, then press Compare.';
    } else if (!canRecognize()) {
      recNote.textContent = 'Record your voice for on-device transcription, or type what you said.';
    }

    var resultEl = ce('div', 'zl-lv-result');
    resultEl.hidden = true;
    panel.appendChild(resultEl);

    function cleanup() {
      alive = false;
      token++;
      speakSeq++;
      stopRec(true);
      stopAllSpeech();
    }

    modal = openVoiceModal({
      title: 'Echo Arm - Shadow Coach',
      kicker: 'Voice',
      wide: true,
      body: panel,
      onClose: cleanup
    });

    function syncRecUi() {
      recBtn.textContent = listening ? 'Stop recording' : 'Record and say it back';
      recBtn.setAttribute('aria-pressed', listening ? 'true' : 'false');
      recBtn.classList.toggle('is-recording', listening);
    }

    function stopRec(silent) {
      if (cloudRec) {
        var cr = cloudRec;
        cloudRec = null;
        if (silent) cr.cancel(); else cr.stop();
        listening = false;
        if (!silent) syncRecUi();
        return;
      }
      var r = sr;
      sr = null;
      if (!r) { listening = false; if (!silent) syncRecUi(); return; }
      if (silent) {
        try { r.onresult = null; r.onerror = null; r.onend = null; } catch (e) {}
      }
      try { r.stop(); } catch (e) { try { r.abort(); } catch (e2) {} }
      listening = false;
      if (!silent) syncRecUi();
    }

    function startRec() {
      if (!alive) return;
      if (!canRecognize()) {
        if (canCloudRecord()) {
          stopAllSpeech();
          var cloudBase = heardEl.value.trim();
          cloudRec = startCloudRec({
            lang: evidenceLang(),
            onDone: function (text) {
              cloudRec = null;
              if (!alive) return;
              heardEl.value = (cloudBase + ' ' + text).replace(/\s+/g, ' ').trim();
              recNote.textContent = 'Recorded. Comparing...';
              listening = false;
              syncRecUi();
              compareEcho();
            },
            onError: function (err) {
              cloudRec = null;
              if (!alive) return;
              listening = false;
              syncRecUi();
              recNote.textContent = 'Could not capture that recording (' + String((err && err.message) || 'microphone') + '). Try again or type what you said.';
            }
          });
          if (cloudRec) {
            listening = true;
            syncRecUi();
            recNote.textContent = 'Recording... say the line, then press Stop.';
            return;
          }
        }
        recNote.textContent = 'Speech and microphone recording are not available here. Type what you said instead.';
        return;
      }
      stopAllSpeech();
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      var r = null;
      try {
        r = new Rec();
        r.continuous = true;
        r.interimResults = true;
        r.lang = evidenceLang();
        r.maxAlternatives = 1;
      } catch (e) {
        recNote.textContent = 'Could not start speech recognition. Type what you said instead.';
        return;
      }
      sr = r;
      listening = true;
      syncRecUi();
      var base = heardEl.value.trim();
      r.onstart = function () {
        if (sr !== r) return;
        recNote.textContent = 'Listening... say the line, then pause or press Stop.';
        syncRecUi();
      };
      r.onresult = function (ev) {
        if (sr !== r) return;
        var finals = '';
        var interim = '';
        try {
          for (var i = 0; i < ev.results.length; i++) {
            var res = ev.results[i];
            if (!res || !res[0]) continue;
            if (res.isFinal) finals += ' ' + res[0].transcript;
            else interim += ' ' + res[0].transcript;
          }
        } catch (e) { return; }
        heardEl.value = (base + ' ' + finals + ' ' + interim).replace(/\s+/g, ' ').trim();
      };
      r.onerror = function (ev) {
        if (sr !== r) return;
        var code = (ev && ev.error) ? String(ev.error) : '';
        if (code === 'no-speech') return;
        if (code === 'not-allowed' || code === 'service-not-allowed') {
          recNote.textContent = 'Microphone access is blocked. Type what you said instead.';
        } else {
          recNote.textContent = 'Could not hear that clearly. Try again or type what you said.';
        }
      };
      r.onend = function () {
        if (sr !== r) return;
        sr = null;
        listening = false;
        syncRecUi();
        if (!alive) return;
        if (heardEl.value.trim()) {
          recNote.textContent = 'Recorded. Comparing...';
          compareEcho();
        } else {
          recNote.textContent = 'No words captured. Try again or type what you said.';
        }
      };
      try {
        r.start();
        recNote.textContent = 'Starting the microphone...';
      } catch (e) {
        sr = null;
        listening = false;
        syncRecUi();
        recNote.textContent = 'Could not start the microphone. Type what you said instead.';
      }
    }

    function toggleRec() {
      if (listening) stopRec(false);
      else startRec();
    }

    function resetEcho(focusHeard) {
      token++;
      speakSeq++;
      stopRec(true);
      stopAllSpeech();
      heardEl.value = '';
      resultEl.hidden = true;
      clearNode(resultEl);
      recNote.textContent = canRecognize()
        ? 'Press record and say the target line.'
        : 'Type what you said, then press Compare.';
      if (focusHeard) {
        try { heardEl.focus({ preventScroll: true }); } catch (e) {}
      }
    }

    function compareEcho() {
      if (!alive) return;
      if (sr || cloudRec) stopRec(true);
      var target = targetEl.value.replace(/\s+/g, ' ').trim();
      var heard = heardEl.value.replace(/\s+/g, ' ').trim();
      if (!target) {
        recNote.textContent = 'Add a target line first.';
        try { targetEl.focus(); } catch (e) {}
        return;
      }
      if (!heard) {
        recNote.textContent = 'Record your voice or type what you said, then compare.';
        try { heardEl.focus(); } catch (e) {}
        return;
      }
      stopAllSpeech();
      token++;
      var my = token;
      resultEl.hidden = false;
      clearNode(resultEl);
      resultEl.appendChild(ce('p', 'zl-lv-status', 'Comparing word by word...'));
      vapi('shadow', { target: target, heard: heard }).then(function (res) {
        if (!alive || my !== token) return;
        var data = normalizeShadowResult(res, target, heard);
        renderEchoResult(data, target, heard);
      });
    }

    function speakSyllables(word, syllables, statusEl) {
      var seq = (syllables && syllables.length) ? syllables.slice() : syllableSplit(word);
      if (!seq.length) seq = [word];
      speakSeq++;
      var my = speakSeq;
      stopAllSpeech();
      statusEl.textContent = 'Slow syllables: ' + seq.join(' - ');
      var i = 0;
      function next() {
        if (!alive || my !== speakSeq) return;
        if (i >= seq.length) {
          statusEl.textContent = 'Now say it once yourself: ' + word;
          return;
        }
        var part = seq[i++];
        speakText(part, { speed: 0.7 }).then(function () {
          if (!alive || my !== speakSeq) return;
          setTimeout(function () { if (alive && my === speakSeq) next(); }, 240);
        });
      }
      next();
    }

    function runWordDrill(word, card, btn, statusEl) {
      if (!canRecognize()) {
        statusEl.textContent = 'Speech recognition is not available. Use Hear it and Slow syllables, then say it aloud.';
        return;
      }
      if (btn.disabled) return;
      stopAllSpeech();
      speakSeq++;
      btn.disabled = true;
      var count = 3;
      statusEl.textContent = 'Get ready: 3';
      var iv = setInterval(function () {
        if (!alive || !card.isConnected) { clearInterval(iv); return; }
        count--;
        if (count > 0) {
          statusEl.textContent = 'Get ready: ' + count;
          return;
        }
        clearInterval(iv);
        statusEl.textContent = 'Say it now...';
        var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
        var r = null;
        try {
          r = new Rec();
          r.continuous = true;
          r.interimResults = true;
          r.lang = evidenceLang();
          r.maxAlternatives = 1;
        } catch (e) {
          statusEl.textContent = 'Could not start the 3-second drill.';
          btn.disabled = false;
          return;
        }
        var said = '';
        var done = false;
        var finish = function () {
          if (done) return;
          done = true;
          try { r.onresult = null; r.onerror = null; r.onend = null; } catch (e) {}
          try { r.stop(); } catch (e) { try { r.abort(); } catch (e2) {} }
          btn.disabled = false;
          if (!alive || !card.isConnected) return;
          if (drillMatches(word, said)) statusEl.textContent = 'Matched: ' + word + '. Nice work.';
          else statusEl.textContent = 'Not quite. Press Hear it, then try the 3-second drill again.';
        };
        r.onresult = function (ev) {
          var t = '';
          try {
            for (var j = 0; j < ev.results.length; j++) {
              if (ev.results[j] && ev.results[j][0]) t += ' ' + ev.results[j][0].transcript;
            }
          } catch (e) {}
          said = t.trim();
        };
        r.onerror = function () {};
        r.onend = function () {};
        try { r.start(); } catch (e) {
          statusEl.textContent = 'Could not start the 3-second drill.';
          btn.disabled = false;
          return;
        }
        setTimeout(finish, 3200);
      }, 700);
    }

    function renderEchoResult(data, target, heard) {
      clearNode(resultEl);
      recNote.textContent = 'Compared. Review the word strip and drill any missed words.';
      var summary = ce('div', 'zl-lv-card zl-echo-summary');
      var score = ce('div', 'zl-echo-score');
      score.appendChild(ce('strong', 'zl-echo-accuracy', String(data.accuracy) + '%'));
      score.appendChild(ce('span', 'zl-echo-accuracy-label', 'word accuracy'));
      summary.appendChild(score);
      var meter = ce('div', 'zl-lv-meter');
      meter.setAttribute('role', 'progressbar');
      meter.setAttribute('aria-label', 'Word accuracy');
      meter.setAttribute('aria-valuemin', '0');
      meter.setAttribute('aria-valuemax', '100');
      meter.setAttribute('aria-valuenow', String(data.accuracy));
      var fill = ce('span', 'zl-lv-meter-fill');
      fill.style.width = Math.max(0, Math.min(100, data.accuracy)) + '%';
      meter.appendChild(fill);
      summary.appendChild(meter);
      summary.appendChild(ce('p', 'zl-lv-note', data.tip));
      resultEl.appendChild(summary);

      var wordRows = [];
      for (var i = 0; i < data.rows.length; i++) {
        if (data.rows[i] && data.rows[i].word) wordRows.push(data.rows[i]);
      }
      if (wordRows.length) {
        var stripEl = ce('div', 'zl-echo-word-strip');
        stripEl.setAttribute('role', 'list');
        stripEl.setAttribute('aria-label', 'Word by word accuracy');
        for (var j = 0; j < wordRows.length && j < 160; j++) {
          var r = wordRows[j];
          var cls = r.level === 'ok' ? 'is-ok' : (r.level === 'close' ? 'is-close' : 'is-miss');
          var span = ce('span', 'zl-echo-word ' + cls, r.word);
          span.setAttribute('role', 'listitem');
          if (r.hint) span.title = r.hint;
          stripEl.appendChild(span);
        }
        resultEl.appendChild(stripEl);
      }

      if (data.missed.length) {
        var drill = ce('div', 'zl-echo-drill');
        drill.appendChild(ce('div', 'zl-lv-label', 'Missed word drill'));
        for (var k = 0; k < data.missed.length && k < 10; k++) {
          (function (entry) {
            var card = ce('div', 'zl-lv-card zl-echo-miss-card');
            card.appendChild(ce('div', 'zl-echo-miss-word', entry.word));
            var sylText = (entry.syllables && entry.syllables.length) ? entry.syllables.join(' - ') : entry.word;
            card.appendChild(ce('div', 'zl-echo-syl', sylText));
            card.appendChild(ce('p', 'zl-echo-mouth', entry.mouth || mouthHint(entry.word)));
            if (entry.hint) card.appendChild(ce('p', 'zl-lv-note', entry.hint));
            var row = ce('div', 'zl-lv-actions');
            var missStatus = ce('div', 'zl-lv-status zl-echo-miss-status');
            missStatus.setAttribute('role', 'status');
            missStatus.setAttribute('aria-live', 'polite');
            var hearBtn = mkBtn('Hear it', 'zl-lv-btn', 'Hear ' + entry.word, function () {
              speakSeq++;
              stopAllSpeech();
              missStatus.textContent = 'Hear it: ' + entry.word;
              speakText(entry.word, { speed: 0.8 });
            });
            var slowBtn = mkBtn('Slow syllables', 'zl-lv-btn', 'Hear ' + entry.word + ' syllable by syllable', function () {
              speakSyllables(entry.word, entry.syllables, missStatus);
            });
            row.appendChild(hearBtn);
            row.appendChild(slowBtn);
            if (canRecognize()) {
              var drillBtn = mkBtn('3-second drill', 'zl-lv-btn-primary', 'Say ' + entry.word + ' after a three second countdown', function () {
                runWordDrill(entry.word, card, drillBtn, missStatus);
              });
              row.appendChild(drillBtn);
            }
            card.appendChild(row);
            card.appendChild(missStatus);
            drill.appendChild(card);
          })(data.missed[k]);
        }
        resultEl.appendChild(drill);
      } else {
        resultEl.appendChild(ce('p', 'zl-lv-note', 'Every word landed. Say it once more for rhythm.'));
      }

      var footer = ce('div', 'zl-lv-actions');
      footer.appendChild(mkBtn('Retry full line', 'zl-lv-btn-primary', 'Clear what I said and try again', function () {
        resetEcho(false);
        if (canRecognize()) startRec();
        else { try { heardEl.focus(); } catch (e) {} }
      }));
      footer.appendChild(mkBtn('Hear target again', 'zl-lv-btn-quiet', 'Hear the target line again', function () {
        speakSeq++;
        stopAllSpeech();
        speakText(target, { speed: 0.95 });
      }));
      resultEl.appendChild(footer);
    }
  }

  // ---------------------------------------------------------------------------
  // Walk and Recall modal
  // ---------------------------------------------------------------------------
  function normalizeWalkItems(res) {
    var arr = null;
    if (Array.isArray(res)) arr = res;
    else if (res && typeof res === 'object') arr = res.items || res.queue || res.cards || res.rows || null;
    if (!Array.isArray(arr)) return [];
    var out = [];
    for (var i = 0; i < arr.length && out.length < 20; i++) {
      var it = arr[i];
      if (!it) continue;
      if (typeof it === 'string') {
        if (it.trim()) out.push({ prompt: it.trim(), answer_text: '', item_id: null });
        continue;
      }
      var prompt = String(it.prompt || it.question || it.front || it.q || '').trim();
      if (!prompt) continue;
      var ans = String(it.answer_text || it.answer || it.back || it.model_answer || '').trim();
      var id = (it.item_id !== undefined) ? it.item_id : ((it.id !== undefined) ? it.id : null);
      var n = Number(id);
      out.push({
        item_id: (id !== null && id !== '' && isFinite(n) && n > 0) ? Math.round(n) : null,
        prompt: prompt,
        answer_text: ans
      });
    }
    return out;
  }

  function openWalkRecall() {
    var alive = true;
    var modal = null;
    var items = [];
    var idx = 0;
    var phase = 'loading';
    var voiceToken = 0;
    var itemStartedAt = 0;
    var thinkTick = 0;
    var pausedVoice = false;

    var panel = ce('div', 'zl-walk');
    var top = ce('div', 'zl-walk-top');
    var progEl = ce('span', 'zl-walk-progress', 'Loading...');
    var modeEl = ce('span', 'zl-walk-mode', 'Walk and Recall');
    top.appendChild(progEl);
    top.appendChild(modeEl);
    var barWrap = ce('div', 'zl-walk-progressbar');
    barWrap.setAttribute('role', 'progressbar');
    barWrap.setAttribute('aria-label', 'Walk progress');
    barWrap.setAttribute('aria-valuemin', '0');
    barWrap.setAttribute('aria-valuemax', '100');
    barWrap.setAttribute('aria-valuenow', '0');
    var barFill = ce('span', 'zl-walk-progress-fill');
    barWrap.appendChild(barFill);
    var orb = ce('div', 'zl-walk-orb');
    orb.setAttribute('aria-hidden', 'true');
    orb.appendChild(ce('span', 'zl-walk-orb-core'));
    var phaseEl = ce('div', 'zl-walk-phase', 'Loading');
    phaseEl.setAttribute('role', 'status');
    phaseEl.setAttribute('aria-live', 'polite');
    var qEl = ce('p', 'zl-walk-q', '');
    var thinkEl = ce('div', 'zl-walk-think');
    thinkEl.hidden = true;
    var thinkRing = buildRing('zl-walk-ring');
    var countEl = ce('span', 'zl-walk-count', '3');
    thinkEl.appendChild(thinkRing);
    thinkEl.appendChild(countEl);
    var ansEl = ce('div', 'zl-walk-a');
    ansEl.hidden = true;
    ansEl.appendChild(ce('div', 'zl-lv-label', 'Answer'));
    var ansText = ce('p', 'zl-walk-answer-text', '');
    ansEl.appendChild(ansText);
    var statusEl = ce('p', 'zl-walk-status', '');
    statusEl.setAttribute('role', 'status');
    statusEl.setAttribute('aria-live', 'polite');
    var actions = ce('div', 'zl-walk-actions');
    var replayBtn = mkBtn('Replay question', 'zl-lv-btn', 'Replay the question', function () { replayCurrent(); });
    var revealBtn = mkBtn('Show answer now', 'zl-lv-btn', 'Reveal the answer now', function () { revealNow(); });
    var voiceBtn = mkBtn('Pause voice', 'zl-lv-btn-quiet', 'Pause or replay the voice', function () { toggleVoice(); });
    var againBtn = mkBtn('Again', 'zl-lv-btn', 'Grade again: show this card sooner', function () { gradeItem('again'); });
    var goodBtn = mkBtn('Got it', 'zl-lv-btn-primary', 'Grade good: I remembered it', function () { gradeItem('good'); });
    var makeBtn = mkBtn('Make flashcards from this chat', 'zl-lv-btn-primary', 'Ask Zivo to make flashcards', function () {
      if (modal) modal.close();
      vask('Make me 5 flashcards from what we just learned in this chat.');
    });
    var exitBtn = mkBtn('End walk', 'zl-lv-btn-quiet', 'End this walk and close', function () { if (modal) modal.close(); });
    actions.appendChild(replayBtn);
    actions.appendChild(revealBtn);
    actions.appendChild(voiceBtn);
    actions.appendChild(againBtn);
    actions.appendChild(goodBtn);
    actions.appendChild(makeBtn);
    actions.appendChild(exitBtn);
    panel.appendChild(top);
    panel.appendChild(barWrap);
    panel.appendChild(orb);
    panel.appendChild(phaseEl);
    panel.appendChild(qEl);
    panel.appendChild(thinkEl);
    panel.appendChild(ansEl);
    panel.appendChild(statusEl);
    panel.appendChild(actions);
    replayBtn.hidden = true;
    revealBtn.hidden = true;
    voiceBtn.hidden = true;
    againBtn.hidden = true;
    goodBtn.hidden = true;
    makeBtn.hidden = true;

    modal = openVoiceModal({
      title: 'Walk and Recall',
      kicker: 'Hands-free audio flashcards',
      wide: true,
      body: panel,
      onClose: cleanup
    });
    if (modal && modal.overlay) modal.overlay.classList.add('zl-walk-dim');

    function cleanup() {
      alive = false;
      voiceToken++;
      clearThink();
      stopAllSpeech();
    }

    function clearThink() {
      if (thinkTick) { clearInterval(thinkTick); thinkTick = 0; }
    }

    function speakParts(parts, onDone) {
      voiceToken++;
      var my = voiceToken;
      var i = 0;
      function step() {
        if (!alive || my !== voiceToken || pausedVoice) return;
        if (i >= parts.length) {
          if (typeof onDone === 'function') onDone();
          return;
        }
        var part = parts[i++];
        if (!part || !String(part).trim()) { step(); return; }
        speakText(part, { speed: 0.95 }).then(function () {
          if (alive && my === voiceToken && !pausedVoice) step();
        });
      }
      step();
    }

    function load() {
      phase = 'loading';
      phaseEl.textContent = 'Loading';
      progEl.hidden = true;
      barWrap.hidden = true;
      qEl.hidden = false;
      qEl.textContent = 'Fetching your walk queue...';
      statusEl.textContent = 'One moment.';
      vapi('walk_queue', {}).then(function (res) {
        if (!alive) return;
        items = normalizeWalkItems(res);
        if (!items.length) {
          renderEmpty();
          return;
        }
        progEl.hidden = false;
        barWrap.hidden = false;
        idx = 0;
        startItem();
      });
    }

    function renderEmpty() {
      phase = 'empty';
      progEl.hidden = true;
      barWrap.hidden = true;
      orb.hidden = true;
      thinkEl.hidden = true;
      ansEl.hidden = true;
      replayBtn.hidden = true;
      revealBtn.hidden = true;
      voiceBtn.hidden = true;
      againBtn.hidden = true;
      goodBtn.hidden = true;
      makeBtn.hidden = false;
      phaseEl.textContent = 'Nothing due';
      qEl.hidden = false;
      qEl.textContent = 'No due flashcards right now.';
      statusEl.textContent = 'Add a few cards or ask Zivo to make a deck from this chat.';
    }

    function startItem() {
      if (!alive) return;
      clearThink();
      voiceToken++;
      stopAllSpeech();
      phase = 'question';
      pausedVoice = false;
      orb.hidden = false;
      itemStartedAt = Date.now();
      var item = items[idx];
      var qText = vplain(item.prompt) || 'Question';
      progEl.textContent = (idx + 1) + ' of ' + items.length;
      barWrap.setAttribute('aria-valuenow', String(Math.round(idx / items.length * 100)));
      barFill.style.width = (idx / items.length * 100) + '%';
      phaseEl.textContent = 'Question';
      qEl.hidden = false;
      qEl.textContent = qText;
      thinkEl.hidden = true;
      ansEl.hidden = true;
      ansText.textContent = '';
      replayBtn.hidden = false;
      replayBtn.textContent = 'Replay question';
      revealBtn.hidden = false;
      revealBtn.disabled = false;
      voiceBtn.hidden = false;
      voiceBtn.textContent = 'Pause voice';
      againBtn.hidden = true;
      goodBtn.hidden = true;
      makeBtn.hidden = true;
      statusEl.textContent = 'Listen to the question, then recall it.';
      speakParts(['Question. ' + qText], function () {
        if (phase === 'question') startThink();
      });
    }

    function startThink() {
      if (!alive || phase === 'answer') return;
      clearThink();
      phase = 'think';
      thinkEl.hidden = false;
      phaseEl.textContent = 'Think';
      statusEl.textContent = 'Three seconds of silence. Recall it before the reveal.';
      revealBtn.hidden = false;
      revealBtn.disabled = false;
      replayBtn.textContent = 'Replay question';
      var t0 = Date.now();
      setRing(thinkRing, 0);
      countEl.textContent = '3';
      thinkTick = setInterval(function () {
        if (!alive || phase !== 'think') { clearThink(); return; }
        var el = Date.now() - t0;
        setRing(thinkRing, el / 3000);
        var rem = Math.max(1, Math.ceil((3000 - el) / 1000));
        countEl.textContent = String(rem);
        if (el >= 3000) {
          clearThink();
          revealAnswer();
        }
      }, 100);
    }

    function revealAnswer() {
      if (!alive) return;
      clearThink();
      phase = 'answer';
      pausedVoice = false;
      thinkEl.hidden = true;
      ansEl.hidden = false;
      revealBtn.hidden = true;
      replayBtn.hidden = false;
      replayBtn.textContent = 'Replay answer';
      againBtn.hidden = false;
      goodBtn.hidden = false;
      voiceBtn.hidden = false;
      voiceBtn.textContent = 'Pause voice';
      phaseEl.textContent = 'Answer';
      var item = items[idx] || {};
      var ans = String(item.answer_text || '').trim();
      var ansPlain = ans ? (vplain(ans) || ans) : '';
      ansText.textContent = ansPlain || 'No answer saved for this card.';
      barWrap.setAttribute('aria-valuenow', String(Math.round((idx + 1) / items.length * 100)));
      barFill.style.width = ((idx + 1) / items.length * 100) + '%';
      statusEl.textContent = 'Grade yourself honestly: Again or Got it.';
      speakParts([ansPlain ? ('Answer. ' + ansPlain) : 'No answer saved for this card.'], null);
    }

    function revealNow() {
      if (!alive || phase === 'answer') return;
      voiceToken++;
      stopAllSpeech();
      revealAnswer();
    }

    function gradeItem(grade) {
      if (!alive || phase !== 'answer') return;
      voiceToken++;
      stopAllSpeech();
      var item = items[idx] || {};
      var elapsed = Math.max(0, Date.now() - itemStartedAt);
      if (item.item_id) {
        postJson('/api/review/grade', {
          item_id: item.item_id,
          grade: (grade === 'again') ? 'again' : 'good',
          elapsed_ms: elapsed
        });
      }
      idx++;
      if (idx >= items.length) finishWalk();
      else startItem();
    }

    function finishWalk() {
      clearThink();
      voiceToken++;
      stopAllSpeech();
      phase = 'done';
      thinkEl.hidden = true;
      ansEl.hidden = true;
      qEl.hidden = false;
      qEl.textContent = 'Walk complete. You reviewed ' + items.length + ' card' + (items.length === 1 ? '' : 's') + '.';
      phaseEl.textContent = 'Complete';
      progEl.hidden = false;
      progEl.textContent = items.length + ' of ' + items.length;
      barWrap.setAttribute('aria-valuenow', '100');
      barFill.style.width = '100%';
      revealBtn.hidden = true;
      replayBtn.hidden = true;
      againBtn.hidden = true;
      goodBtn.hidden = true;
      voiceBtn.hidden = true;
      statusEl.textContent = 'Nice walk. Keep moving.';
      speakParts(['Walk complete. You reviewed ' + items.length + ' cards.'], null);
    }

    function replayCurrent() {
      if (!alive) return;
      if (phase === 'loading' || phase === 'empty' || phase === 'done') return;
      pausedVoice = false;
      voiceBtn.textContent = 'Pause voice';
      if (phase === 'answer') {
        voiceToken++;
        stopAllSpeech();
        speakParts([ansText.textContent || 'No answer saved for this card.'], null);
        return;
      }
      phase = 'question';
      clearThink();
      stopAllSpeech();
      thinkEl.hidden = true;
      ansEl.hidden = true;
      revealBtn.hidden = false;
      revealBtn.disabled = false;
      againBtn.hidden = true;
      goodBtn.hidden = true;
      phaseEl.textContent = 'Question';
      replayBtn.hidden = false;
      replayBtn.textContent = 'Replay question';
      statusEl.textContent = 'Listen to the question, then recall it.';
      speakParts(['Question. ' + (qEl.textContent || '')], function () {
        if (phase === 'question') startThink();
      });
    }

    function toggleVoice() {
      if (!alive) return;
      if (phase === 'loading' || phase === 'empty' || phase === 'done') return;
      if (pausedVoice) {
        pausedVoice = false;
        replayCurrent();
        return;
      }
      pausedVoice = true;
      voiceToken++;
      stopAllSpeech();
      voiceBtn.textContent = 'Say again';
      statusEl.textContent = 'Voice paused. Press Say again to replay this part.';
    }

    load();
  }

  // ---------------------------------------------------------------------------
  // Two-Host Recap modal
  // ---------------------------------------------------------------------------
  function normalizeRecapLines(res) {
    res = (res && typeof res === 'object') ? res : {};
    var arr = Array.isArray(res.lines) ? res.lines
      : (Array.isArray(res.script) ? res.script
        : (Array.isArray(res.script_lines) ? res.script_lines : []));
    var out = [];
    for (var i = 0; i < arr.length && out.length < 16; i++) {
      var it = arr[i];
      if (!it) continue;
      var speaker = 'coach';
      var text = '';
      var voice = '';
      if (typeof it === 'string') {
        text = it;
        speaker = (i % 2 === 1) ? 'student' : 'coach';
      } else {
        var rawSp = String(it.speaker || it.role || '').toLowerCase();
        speaker = (rawSp === 'student' || rawSp === 'learner' || rawSp === 'milo' || rawSp === 'arthur') ? 'student' : 'coach';
        text = String(it.text || it.line || it.say || '').trim();
        voice = String(it.voice || '').trim();
      }
      if (!text) continue;
      var vlow = voice.toLowerCase();
      if (vlow === 'mia' || vlow === 'chloe' || vlow === 'hf_alpha') voice = 'nora';
      else if (vlow === 'milo' || vlow === 'dean' || vlow === 'hm_omega') voice = 'arthur';
      if (voice !== 'nora' && voice !== 'arthur') {
        voice = (speaker === 'student') ? 'arthur' : 'nora';
      }
      speaker = (voice === 'arthur') ? 'student' : 'coach';
      out.push({ speaker: speaker, text: text, voice: voice });
    }
    return out;
  }

  function fallbackRecapLines() {
    var lines = [];
    var rows = document.querySelectorAll('#thread .msg.ai');
    var userRows = document.querySelectorAll('#thread .msg.user');
    var userText = '';
    if (userRows.length) {
      var ur = userRows[userRows.length - 1];
      userText = vplain(typeof ur._messageText === 'string' ? ur._messageText : (ur.textContent || ''));
    }
    lines.push({ speaker: 'coach', text: "Welcome back. Let's recap what we covered in this chat.", voice: 'nora' });
    if (userText) lines.push({ speaker: 'student', text: 'I asked: ' + truncateText(userText, 110), voice: 'arthur' });
    var picked = [];
    for (var i = Math.max(0, rows.length - 3); i < rows.length; i++) {
      var txt = rows[i]._replyText || (rows[i].querySelector('.ai-text') ? rows[i].querySelector('.ai-text').textContent : '') || '';
      var sents = splitSentences(vplain(txt));
      if (sents.length) picked.push(truncateText(sents.slice(0, 2).join(' '), 220));
    }
    if (picked.length) {
      for (var p = 0; p < picked.length; p++) {
        lines.push({ speaker: 'coach', text: (p === 0 ? 'The key idea was this: ' : 'Then we added: ') + picked[p], voice: 'nora' });
        if (p === 0) {
          lines.push({ speaker: 'student', text: 'So it is less about memorising steps and more about seeing how the parts connect?', voice: 'arthur' });
        }
      }
      lines.push({ speaker: 'student', text: 'Can I try explaining the main idea out loud before we finish?', voice: 'arthur' });
      lines.push({ speaker: 'coach', text: 'Yes. Say it in your own words in one minute, then check what you missed.', voice: 'nora' });
    } else {
      lines.push({ speaker: 'student', text: 'What should I focus on first?', voice: 'arthur' });
      lines.push({ speaker: 'coach', text: 'Pick one thing you want to understand, and teach it back in one minute.', voice: 'nora' });
    }
    return lines;
  }

  function pickEndQuestion(res, lines) {
    res = (res && typeof res === 'object') ? res : {};
    var q = String(res.question || res.end_question || res.quiz_question || '').trim();
    if (q) return q;
    for (var i = lines.length - 1; i >= 0; i--) {
      if (lines[i].text && /\?[\s"')\]]*$/.test(lines[i].text)) return lines[i].text;
    }
    var zl = getZL();
    var st = zl && zl.state;
    if (st && typeof st === 'object') {
      if (Array.isArray(st.next_steps) && st.next_steps.length && st.next_steps[0] && st.next_steps[0].prompt) {
        return String(st.next_steps[0].prompt);
      }
      if (Array.isArray(st.three_things) && st.three_things.length && typeof st.three_things[0] === 'string') {
        return 'Can you explain this in your own words: ' + st.three_things[0] + '?';
      }
    }
    return 'What is one thing from this chat you could explain to a friend in one minute?';
  }

  function recapChapterLabel(i) {
    var ci = Math.floor(i / 3);
    return 'Chapter ' + (ci + 1) + ': ' + (CHAPTER_NAMES[ci] || 'Recap');
  }

  function openRecap() {
    var alive = true;
    var modal = null;
    var lines = [];
    var title = 'Two-Host Recap';
    var endQuestion = '';
    var current = 0;
    var playing = false;
    var paused = false;
    var token = 0;
    var lineEls = [];

    var panel = ce('div', 'zl-recap');
    panel.appendChild(ce('p', 'zl-lv-note', 'A short two-voice recap: Nora the coach and Arthur the curious student. Tap any line to play from there.'));
    var titleEl = ce('h3', 'zl-recap-title', 'Writing your recap...');
    panel.appendChild(titleEl);
    var statusEl = ce('p', 'zl-lv-status', 'Building the script...');
    statusEl.setAttribute('role', 'status');
    statusEl.setAttribute('aria-live', 'polite');
    panel.appendChild(statusEl);
    var chaptersEl = ce('div', 'zl-recap-chapters');
    panel.appendChild(chaptersEl);
    var controls = ce('div', 'zl-recap-controls');
    var playBtn = mkBtn('Play recap', 'zl-lv-btn-primary', 'Play or pause the recap', function () { togglePlay(); });
    var stopBtn = mkBtn('Stop', 'zl-lv-btn', 'Stop the recap', function () { stopPlayback(); });
    var dlBtn = mkBtn('Download script', 'zl-lv-btn-quiet', 'Download the recap transcript', function () { downloadScript(); });
    var closeBtn = mkBtn('Close', 'zl-lv-btn-quiet', 'Close the recap', function () { if (modal) modal.close(); });
    controls.appendChild(playBtn);
    controls.appendChild(stopBtn);
    controls.appendChild(dlBtn);
    controls.appendChild(closeBtn);
    panel.appendChild(controls);
    var endBox = ce('div', 'zl-recap-end');
    endBox.hidden = true;
    endBox.appendChild(ce('div', 'zl-lv-kicker', 'One question before you go'));
    var endText = ce('p', 'zl-recap-q', '');
    endBox.appendChild(endText);
    var askBtn = mkBtn('Answer this question', 'zl-lv-btn-primary', 'Close the recap and answer the final question', function () {
      if (modal) modal.close();
      vask(endQuestion);
    });
    endBox.appendChild(askBtn);
    panel.appendChild(endBox);

    playBtn.disabled = true;
    stopBtn.disabled = true;
    dlBtn.disabled = true;

    modal = openVoiceModal({
      title: 'Two-Host Recap',
      kicker: 'Coach and Curious Student',
      wide: true,
      body: panel,
      onClose: cleanup
    });

    function cleanup() {
      alive = false;
      token++;
      stopAllSpeech();
    }

    function hideEnd() {
      endBox.hidden = true;
    }

    function showEnd() {
      endText.textContent = endQuestion;
      endBox.hidden = false;
    }

    function updateControls() {
      if (playing) playBtn.textContent = 'Pause';
      else if (paused) playBtn.textContent = 'Resume';
      else playBtn.textContent = 'Play recap';
      playBtn.disabled = !lines.length;
      stopBtn.disabled = !(playing || paused || current > 0);
      dlBtn.disabled = !lines.length;
    }

    function highlight(n, finished) {
      for (var i = 0; i < lineEls.length; i++) {
        var el = lineEls[i];
        if (!el) continue;
        el.classList.toggle('is-current', n >= 0 && i === n);
        el.classList.toggle('is-played', finished ? true : (n >= 0 && i < n));
      }
    }

    function startFrom(i) {
      if (!alive || !lines.length) return;
      token++;
      var my = token;
      stopAllSpeech();
      playing = true;
      paused = false;
      hideEnd();
      updateControls();
      function step(n) {
        if (!alive || my !== token) return;
        if (n >= lines.length) {
          playing = false;
          paused = false;
          current = lines.length;
          highlight(-1, true);
          updateControls();
          showEnd();
          statusEl.textContent = 'Recap finished. Try the question below.';
          return;
        }
        current = n;
        highlight(n, false);
        var line = lines[n];
        statusEl.textContent = 'Playing line ' + (n + 1) + ' of ' + lines.length + ' - ' + (line.speaker === 'student' ? 'Arthur' : 'Nora') + '.';
        speakText(line.text, { voice: line.voice, speed: 1 }).then(function () {
          if (!alive || my !== token) return;
          step(n + 1);
        });
      }
      step(i);
    }

    function togglePlay() {
      if (!alive || !lines.length) return;
      if (playing) {
        token++;
        stopAllSpeech();
        playing = false;
        paused = true;
        current = Math.max(0, Math.min(current, lines.length - 1));
        updateControls();
        statusEl.textContent = 'Paused at line ' + (current + 1) + '.';
        return;
      }
      startFrom(paused ? Math.min(current, lines.length - 1) : 0);
    }

    function stopPlayback() {
      token++;
      stopAllSpeech();
      playing = false;
      paused = false;
      current = 0;
      highlight(-1, false);
      hideEnd();
      updateControls();
      statusEl.textContent = 'Stopped.';
    }

    function downloadScript() {
      try {
        var parts = ['Zivo Two-Host Recap', title, ''];
        for (var i = 0; i < lines.length; i++) {
          if (i % 3 === 0) parts.push(recapChapterLabel(i));
          var line = lines[i];
          parts.push((line.speaker === 'student' ? 'Arthur (Curious Student)' : 'Nora (Coach)') + ': ' + line.text);
          parts.push('');
        }
        parts.push('Final question: ' + endQuestion);
        var blob = new Blob([parts.join('\n')], { type: 'text/plain;charset=utf-8' });
        var url = URL.createObjectURL(blob);
        var a = document.createElement('a');
        a.href = url;
        a.download = 'zivo-two-host-recap.txt';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () { try { URL.revokeObjectURL(url); } catch (e) {} }, 2000);
        vtoast('Recap script downloaded.');
      } catch (e) {
        vtoast('Could not download the recap script.');
      }
    }

    function makeLineEl(line, i) {
      var el = ce('div', 'zl-recap-line');
      el.setAttribute('role', 'button');
      el.tabIndex = 0;
      el.setAttribute('aria-label', 'Play line ' + (i + 1) + ', ' + (line.speaker === 'student' ? 'Arthur, Curious Student' : 'Nora, Coach'));
      var who = ce('span', 'zl-recap-who ' + (line.speaker === 'student' ? 'is-student' : 'is-coach'), line.speaker === 'student' ? 'Arthur - Curious Student' : 'Nora - Coach');
      var txt = ce('p', 'zl-recap-text', line.text);
      el.appendChild(who);
      el.appendChild(txt);
      el.addEventListener('click', function (ev) { ev.preventDefault(); startFrom(i); });
      el.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); startFrom(i); }
      });
      return el;
    }

    function render() {
      titleEl.textContent = title;
      clearNode(chaptersEl);
      lineEls = [];
      for (var i = 0; i < lines.length; i++) {
        if (i % 3 === 0) {
          chaptersEl.appendChild(ce('div', 'zl-recap-chapter', recapChapterLabel(i)));
        }
        var el = makeLineEl(lines[i], i);
        lineEls.push(el);
        chaptersEl.appendChild(el);
      }
      current = 0;
      playing = false;
      paused = false;
      updateControls();
      statusEl.textContent = 'Ready. Press Play recap or tap any line.';
    }

    function load() {
      vapi('recap', { session_id: vsid() }).then(function (res) {
        if (!alive) return;
        res = (res && typeof res === 'object') ? res : {};
        lines = normalizeRecapLines(res);
        if (!lines.length) lines = fallbackRecapLines();
        title = String(res.title || 'Two-Host Recap');
        endQuestion = pickEndQuestion(res, lines);
        render();
      });
    }

    load();
  }

  // ---------------------------------------------------------------------------
  // Say-It-Exam helpers and modal
  // ---------------------------------------------------------------------------
  var _fillerRegex = null;

  function fillerPattern() {
    if (_fillerRegex) return new RegExp(_fillerRegex.source, _fillerRegex.flags);
    var sorted = FILLER_PHRASES.slice().sort(function (a, b) { return b.length - a.length; });
    var src = '\\b(' + sorted.map(escapeRegExp).join('|') + ')\\b';
    try { _fillerRegex = new RegExp(src, 'gi'); } catch (e) { return null; }
    return new RegExp(_fillerRegex.source, _fillerRegex.flags);
  }

  function fillerMatches(text) {
    var pattern = fillerPattern();
    var out = [];
    if (!pattern) return out;
    var m;
    while ((m = pattern.exec(String(text || ''))) !== null) {
      out.push({ index: m.index, text: m[0] });
      if (m[0].length === 0) pattern.lastIndex++;
      if (out.length > 200) break;
    }
    return out;
  }

  function localExamMetrics(transcript, seconds, pauses) {
    var words = wordsOf(transcript).length;
    var secs = Math.max(1, Number(seconds) || 1);
    var wpm = Math.round(words / (secs / 60));
    var fillerCount = fillerMatches(transcript).length;
    var pauseArr = [];
    if (Array.isArray(pauses)) {
      for (var i = 0; i < pauses.length; i++) {
        var p = Number(pauses[i]);
        if (isFinite(p) && p > 0) pauseArr.push(p);
      }
    }
    var longPauses = 0;
    var pauseSum = 0;
    for (var j = 0; j < pauseArr.length; j++) {
      if (pauseArr[j] >= 2) longPauses++;
      pauseSum += pauseArr[j];
    }
    var pauseRatio = Math.max(0, Math.min(1, pauseSum / secs));
    var clarity = 100 - fillerCount * 4 - longPauses * 5;
    if (wpm > 175) clarity -= Math.round((wpm - 175) * 0.3);
    if (wpm > 0 && wpm < 75) clarity -= Math.round((75 - wpm) * 0.3);
    clarity -= Math.round(pauseRatio * 10);
    clarity = Math.max(0, Math.min(100, Math.round(clarity)));
    return {
      wpm: wpm,
      words: words,
      filler_count: fillerCount,
      fillers: fillerCount,
      long_pauses: longPauses,
      pause_ratio: Math.round(pauseRatio * 100) / 100,
      clarity: clarity
    };
  }

  function numberOr(v, fallback) {
    if (Array.isArray(v)) v = v.length;
    if (typeof v === 'string') v = parseFloat(v.replace(/[^0-9.\-]/g, ''));
    var n = Number(v);
    return isFinite(n) ? n : fallback;
  }

  function pickNum(keys, obj, fallback) {
    for (var i = 0; i < keys.length; i++) {
      var v = obj[keys[i]];
      if (v === undefined || v === null) continue;
      var n = numberOr(v, NaN);
      if (isFinite(n)) return n;
    }
    return fallback;
  }

  function normalizeExamResult(res, transcript, seconds, pauses) {
    res = (res && typeof res === 'object') ? res : {};
    var m = (res.metrics && typeof res.metrics === 'object') ? res.metrics : res;
    var local = localExamMetrics(transcript, seconds, pauses);
    var model = String(res.model_answer || res.sample_answer || res.sample || res.model || m.model_answer || '').trim();
    if (!model && res.lesson && typeof res.lesson === 'object') {
      model = String(res.lesson.model || res.lesson.answer || '').trim();
    }
    var hasServerMetrics = m !== res || (res.metrics && typeof res.metrics === 'object');
    if (!hasServerMetrics) {
      hasServerMetrics = (m.wpm !== undefined && m.wpm !== null) || (m.clarity !== undefined && m.clarity !== null) || (m.filler_count !== undefined && m.filler_count !== null);
    }
    return {
      wpm: Math.round(pickNum(['wpm'], m, local.wpm)),
      words: Math.round(pickNum(['words', 'word_count'], m, local.words)),
      fillers: Math.round(pickNum(['filler_count', 'fillers'], m, local.filler_count)),
      long_pauses: Math.round(pickNum(['long_pauses', 'long_pause_count'], m, local.long_pauses)),
      pause_ratio: Math.round(pickNum(['pause_ratio'], m, local.pause_ratio) * 100) / 100,
      clarity: Math.max(0, Math.min(100, Math.round(pickNum(['clarity', 'clarity_pct', 'clarity_score'], m, local.clarity)))),
      model_answer: model,
      coach_followup: String(res.coach_followup || res.followup || res.follow_up || m.coach_followup || '').trim(),
      fallback: !hasServerMetrics
    };
  }

  function highlightHesitations(container, text) {
    var pattern = fillerPattern();
    var src = String(text || '');
    if (!pattern) { container.textContent = src; return; }
    pattern.lastIndex = 0;
    var last = 0;
    var m;
    while ((m = pattern.exec(src)) !== null) {
      if (m[0].length === 0) { pattern.lastIndex++; continue; }
      if (m.index > last) container.appendChild(document.createTextNode(src.slice(last, m.index)));
      var span = ce('span', 'zl-exam-hes', m[0]);
      span.title = 'Filler or hesitation';
      container.appendChild(span);
      last = m.index + m[0].length;
      if (last >= src.length) break;
    }
    if (last < src.length) container.appendChild(document.createTextNode(src.slice(last)));
  }

  function defaultExamPrompt() {
    var sel = '';
    try { sel = String(window.getSelection ? window.getSelection().toString() : '').trim(); } catch (e) {}
    if (sel && sel.length > 6 && sel.length < 240) return sel.replace(/\s+/g, ' ');
    var zl = getZL();
    var st = zl && zl.state;
    if (st && typeof st === 'object') {
      if (st.block && st.block.title) return 'Explain ' + String(st.block.title) + ' as a spoken exam answer.';
      if (Array.isArray(st.three_things) && st.three_things.length && typeof st.three_things[0] === 'string') {
        return 'Explain in your own words: ' + st.three_things[0];
      }
      if (Array.isArray(st.next_steps) && st.next_steps.length && st.next_steps[0] && st.next_steps[0].title) {
        return 'Explain ' + String(st.next_steps[0].title) + ' as a spoken exam answer.';
      }
    }
    var u = lastUserRow();
    var ut = '';
    if (u) ut = vplain(typeof u._messageText === 'string' ? u._messageText : (u.textContent || ''));
    if (ut && ut.length > 6) return truncateText(ut, 160);
    return 'Explain the main idea from this chat as a spoken exam answer.';
  }

  function openSayExam() {
    var alive = true;
    var modal = null;
    var sr = null;
    var listening = false;
    var srBlocked = false;
    var tickId = 0;
    var startedAt = 0;
    var endAt = 0;
    var durationSec = 60;
    var finished = false;
    var submitted = false;
    var gaps = [];
    var lastInputTs = 0;
    var lastResultTs = 0;
    var token = 0;
    var speakSeq = 0;

    var panel = ce('div', 'zl-exam');
    panel.appendChild(ce('p', 'zl-lv-note', 'A timed speaking mock with a Fluency X-Ray. Speak or type your answer; pauses and filler words are tracked.'));

    var promptLabel = ce('label', 'zl-lv-label', 'Prompt or topic');
    var promptId = 'zlExamPrompt' + (++V.modalSeq);
    promptLabel.setAttribute('for', promptId);
    var promptEl = ce('textarea', 'zl-lv-textarea');
    promptEl.id = promptId;
    promptEl.rows = 2;
    promptEl.value = defaultExamPrompt();
    panel.appendChild(promptLabel);
    panel.appendChild(promptEl);

    var setupEl = ce('div', 'zl-exam-setup');
    var setupRow = ce('div', 'zl-lv-row');
    setupRow.appendChild(ce('span', 'zl-lv-label', 'Timer'));
    var d60 = mkBtn('60 seconds', 'zl-lv-btn zl-exam-dur', 'Set a 60 second timer', function () { setDuration(60); });
    var d90 = mkBtn('90 seconds', 'zl-lv-btn zl-exam-dur', 'Set a 90 second timer', function () { setDuration(90); });
    d60.setAttribute('aria-pressed', 'true');
    d90.setAttribute('aria-pressed', 'false');
    setupRow.appendChild(d60);
    setupRow.appendChild(d90);
    setupEl.appendChild(setupRow);
    var setupNote = ce('p', 'zl-lv-note', canRecognize()
      ? 'Press Start and begin speaking. You can also type in the live transcript box. Press Finish when you are done.'
      : 'Speech recognition is not available in this browser, so you will type your answer. Long gaps between words count as pauses.');
    setupEl.appendChild(setupNote);
    var setupActions = ce('div', 'zl-lv-actions');
    var startBtn = mkBtn('Start exam', 'zl-lv-btn-primary', 'Start the timed speaking exam', function () { startExam(); });
    setupActions.appendChild(startBtn);
    setupEl.appendChild(setupActions);
    panel.appendChild(setupEl);

    var liveEl = ce('div', 'zl-exam-live');
    liveEl.hidden = true;
    var liveHead = ce('div', 'zl-exam-live-head');
    var clockEl = ce('div', 'zl-exam-clock', '1:00');
    clockEl.setAttribute('role', 'timer');
    var clockWrap = ce('div', 'zl-exam-bar');
    clockWrap.setAttribute('role', 'progressbar');
    clockWrap.setAttribute('aria-label', 'Exam time');
    clockWrap.setAttribute('aria-valuemin', '0');
    clockWrap.setAttribute('aria-valuemax', '100');
    clockWrap.setAttribute('aria-valuenow', '0');
    var clockFill = ce('span', 'zl-exam-bar-fill');
    clockWrap.appendChild(clockFill);
    liveHead.appendChild(clockEl);
    liveHead.appendChild(clockWrap);
    liveEl.appendChild(liveHead);
    var recNote = ce('p', 'zl-lv-status', '');
    recNote.setAttribute('role', 'status');
    recNote.setAttribute('aria-live', 'polite');
    liveEl.appendChild(recNote);
    var liveArea = ce('textarea', 'zl-lv-textarea zl-exam-answer');
    liveArea.rows = 5;
    liveArea.spellcheck = false;
    liveArea.setAttribute('aria-label', 'Your spoken or typed answer');
    liveArea.placeholder = 'Your words appear here as you speak. You can fix misheard words before finishing.';
    liveEl.appendChild(liveArea);
    var liveActions = ce('div', 'zl-lv-actions');
    var finishBtn = mkBtn('Finish and grade', 'zl-lv-btn-primary', 'Finish the exam and grade my answer', function () { finishExam(false); });
    var cancelBtn = mkBtn('Cancel', 'zl-lv-btn-quiet', 'Cancel this exam', function () { resetSetup(); });
    liveActions.appendChild(finishBtn);
    liveActions.appendChild(cancelBtn);
    liveEl.appendChild(liveActions);
    panel.appendChild(liveEl);

    var resultEl = ce('div', 'zl-exam-result');
    resultEl.hidden = true;
    panel.appendChild(resultEl);
    var statusEl = ce('p', 'zl-lv-status', '');
    statusEl.setAttribute('role', 'status');
    statusEl.setAttribute('aria-live', 'polite');
    panel.appendChild(statusEl);

    modal = openVoiceModal({
      title: 'Say-It Exam',
      kicker: 'Timed speaking mock',
      wide: true,
      body: panel,
      onClose: cleanup
    });

    function cleanup() {
      alive = false;
      token++;
      speakSeq++;
      if (tickId) { clearInterval(tickId); tickId = 0; }
      stopSRHard();
      stopAllSpeech();
    }

    function setDuration(sec) {
      if (tickId) return;
      durationSec = (sec === 90) ? 90 : 60;
      d60.setAttribute('aria-pressed', durationSec === 60 ? 'true' : 'false');
      d90.setAttribute('aria-pressed', durationSec === 90 ? 'true' : 'false');
      clockEl.textContent = durationSec === 90 ? '1:30' : '1:00';
    }

    function updateClock() {
      var remaining = Math.max(0, endAt - Date.now());
      var secs = Math.ceil(remaining / 1000);
      var mm = Math.floor(secs / 60);
      var ss = secs % 60;
      clockEl.textContent = mm + ':' + (ss < 10 ? '0' + ss : String(ss));
      var frac = durationSec > 0 ? Math.max(0, Math.min(1, 1 - remaining / (durationSec * 1000))) : 0;
      clockFill.style.width = (frac * 100) + '%';
      clockWrap.setAttribute('aria-valuenow', String(Math.round(frac * 100)));
    }

    function tick() {
      if (!alive || submitted) return;
      if (Date.now() >= endAt) {
        updateClock();
        finishExam(true);
        return;
      }
      updateClock();
    }

    function stopSRHard() {
      var r = sr;
      sr = null;
      listening = false;
      if (!r) return;
      try { r.onstart = null; r.onresult = null; r.onerror = null; r.onend = null; } catch (e) {}
      try { r.stop(); } catch (e) { try { r.abort(); } catch (e2) {} }
    }

    function startSR() {
      if (!alive || finished || submitted || srBlocked || sr) return;
      if (!canRecognize()) return;
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      var r = null;
      try {
        r = new Rec();
        r.continuous = true;
        r.interimResults = true;
        r.lang = evidenceLang();
        r.maxAlternatives = 1;
      } catch (e) { srBlocked = true; return; }
      sr = r;
      var base = liveArea.value.trim();
      r.onstart = function () { if (sr === r) listening = true; };
      r.onresult = function (ev) {
        if (sr !== r || finished || submitted) return;
        var now = Date.now();
        if (lastResultTs && now - lastResultTs >= 1500) {
          gaps.push(Math.min(30, Math.round((now - lastResultTs) / 100) / 10));
        }
        lastResultTs = now;
        var finals = '';
        var interim = '';
        try {
          for (var i = 0; i < ev.results.length; i++) {
            var res = ev.results[i];
            if (!res || !res[0]) continue;
            if (res.isFinal) finals += ' ' + res[0].transcript;
            else interim += ' ' + res[0].transcript;
          }
        } catch (e) { return; }
        liveArea.value = (base + ' ' + finals + ' ' + interim).replace(/\s+/g, ' ').trim();
      };
      r.onerror = function (ev) {
        if (sr !== r) return;
        var code = (ev && ev.error) ? String(ev.error) : '';
        if (code === 'no-speech' || code === 'aborted') return;
        srBlocked = true;
        if (code === 'not-allowed' || code === 'service-not-allowed' || code === 'audio-capture') {
          recNote.textContent = 'Microphone access is blocked. Keep typing your answer in the box.';
        } else {
          recNote.textContent = 'Speech recognition paused. You can keep typing your answer in the box.';
        }
      };
      r.onend = function () {
        if (sr === r) sr = null;
        listening = false;
        if (alive && !finished && !submitted && !srBlocked) {
          setTimeout(function () {
            if (alive && !finished && !submitted && !srBlocked && !sr) startSR();
          }, 250);
        }
      };
      try { r.start(); } catch (e) { sr = null; srBlocked = true; }
    }

    function resetSetup() {
      token++;
      speakSeq++;
      if (tickId) { clearInterval(tickId); tickId = 0; }
      stopSRHard();
      stopAllSpeech();
      finished = false;
      submitted = false;
      gaps = [];
      lastInputTs = 0;
      lastResultTs = 0;
      liveEl.hidden = true;
      resultEl.hidden = true;
      clearNode(resultEl);
      setupEl.hidden = false;
      d60.disabled = false;
      d90.disabled = false;
      startBtn.disabled = false;
      statusEl.textContent = '';
      recNote.textContent = '';
      liveArea.value = '';
    }

    function startExam() {
      if (!alive) return;
      token++;
      speakSeq++;
      if (tickId) { clearInterval(tickId); tickId = 0; }
      stopSRHard();
      stopAllSpeech();
      finished = false;
      submitted = false;
      srBlocked = false;
      gaps = [];
      lastInputTs = 0;
      lastResultTs = 0;
      liveArea.value = '';
      setupEl.hidden = true;
      liveEl.hidden = false;
      resultEl.hidden = true;
      clearNode(resultEl);
      statusEl.textContent = '';
      d60.disabled = true;
      d90.disabled = true;
      startedAt = Date.now();
      endAt = startedAt + durationSec * 1000;
      updateClock();
      tickId = setInterval(tick, 200);
      if (canRecognize()) {
        liveArea.placeholder = 'Your words appear here as you speak. You can fix misheard words before finishing.';
        recNote.textContent = 'Listening. Speak your answer; pauses are tracked.';
        startSR();
      } else {
        liveArea.placeholder = 'Speech recognition is not available in this browser. Type your answer here.';
        recNote.textContent = 'Typing mode: type your answer at your own pace. Long gaps between words count as pauses.';
        try { liveArea.focus({ preventScroll: true }); } catch (e) {}
      }
      try { liveEl.scrollIntoView({ block: 'nearest' }); } catch (e) {}
    }

    liveArea.addEventListener('input', function () {
      if (!alive || finished || submitted) return;
      var now = Date.now();
      if (lastInputTs && now - lastInputTs >= 2500 && liveArea.value.trim()) {
        gaps.push(Math.min(30, Math.round((now - lastInputTs) / 100) / 10));
      }
      lastInputTs = now;
    });

    function finishExam(auto) {
      if (!alive || submitted) return;
      var transcript = liveArea.value.replace(/\s+/g, ' ').trim();
      if (!transcript) {
        if (auto) {
          if (tickId) { clearInterval(tickId); tickId = 0; }
          stopSRHard();
          finished = true;
          clockEl.textContent = '0:00';
          recNote.textContent = 'Time is up, but nothing was captured. Speak or type your answer, then press Finish and grade.';
          try { liveArea.focus({ preventScroll: true }); } catch (e) {}
        } else {
          recNote.textContent = 'Type or record your answer first, then press Finish and grade.';
          try { liveArea.focus({ preventScroll: true }); } catch (e) {}
        }
        return;
      }
      finished = true;
      submitted = true;
      if (tickId) { clearInterval(tickId); tickId = 0; }
      stopSRHard();
      stopAllSpeech();
      speakSeq++;
      var elapsed = Math.max(5, Math.min(300, Math.round((Date.now() - startedAt) / 1000)));
      if (auto) elapsed = Math.max(elapsed, durationSec);
      var promptText = promptEl.value.replace(/\s+/g, ' ').trim();
      var pauses = [];
      for (var i = 0; i < gaps.length && pauses.length < 60; i++) {
        var g = Number(gaps[i]);
        if (isFinite(g) && g >= 1) pauses.push(Math.round(g * 10) / 10);
      }
      liveEl.hidden = true;
      resultEl.hidden = false;
      clearNode(resultEl);
      resultEl.appendChild(ce('p', 'zl-lv-status', 'Scoring your answer...'));
      var my = ++token;
      vapi('say_exam', { transcript: transcript, seconds: elapsed, pauses: pauses, prompt: promptText }).then(function (res) {
        if (!alive || my !== token) return;
        var data = normalizeExamResult(res, transcript, elapsed, pauses);
        renderExamResult(data, transcript, promptText, elapsed);
      });
    }

    function statClass(kind, value) {
      if (kind === 'wpm') return (value >= 100 && value <= 165) ? 'is-good' : ((value >= 75 && value <= 190) ? 'is-mid' : 'is-low');
      if (kind === 'fillers') return value <= 2 ? 'is-good' : (value <= 6 ? 'is-mid' : 'is-low');
      if (kind === 'pauses') return value <= 1 ? 'is-good' : (value <= 3 ? 'is-mid' : 'is-low');
      return value >= 75 ? 'is-good' : (value >= 50 ? 'is-mid' : 'is-low');
    }

    function makeStat(kind, value, label) {
      var card = ce('div', 'zl-lv-stat zl-exam-stat ' + statClass(kind, value));
      card.appendChild(ce('strong', 'zl-exam-stat-num', String(value)));
      card.appendChild(ce('span', 'zl-exam-stat-label', label));
      return card;
    }

    function renderExamResult(data, transcript, promptText, elapsed) {
      clearNode(resultEl);
      statusEl.textContent = 'Scored in ' + elapsed + ' seconds. Replay your answer or ask Zivo to coach.';
      var grid = ce('div', 'zl-exam-metrics');
      grid.appendChild(makeStat('wpm', data.wpm, 'words per min'));
      grid.appendChild(makeStat('fillers', data.fillers, 'filler words'));
      grid.appendChild(makeStat('pauses', data.long_pauses, 'long pauses (2s+)'));
      grid.appendChild(makeStat('clarity', data.clarity + '%', 'clarity'));
      resultEl.appendChild(grid);
      resultEl.appendChild(ce('p', 'zl-lv-note', data.words + ' words in ' + elapsed + ' seconds. Long-pause share: ' + Math.round((data.pause_ratio || 0) * 100) + '%.'));

      resultEl.appendChild(ce('div', 'zl-lv-label', 'Hesitation X-Ray'));
      var xray = ce('div', 'zl-exam-xray');
      highlightHesitations(xray, transcript);
      resultEl.appendChild(xray);

      resultEl.appendChild(ce('div', 'zl-lv-label', 'Model answer'));
      if (data.model_answer) {
        var model = ce('div', 'zl-lv-card zl-exam-model', data.model_answer);
        resultEl.appendChild(model);
        var modelRow = ce('div', 'zl-lv-actions');
        modelRow.appendChild(mkBtn('Hear model answer', 'zl-lv-btn-quiet', 'Hear the model answer', function () {
          speakSeq++;
          stopAllSpeech();
          statusEl.textContent = 'Playing the model answer.';
          speakText(data.model_answer, { speed: 0.95 });
        }));
        resultEl.appendChild(modelRow);
      } else {
        resultEl.appendChild(ce('p', 'zl-lv-note', 'No model answer yet. Ask Zivo to coach, and it will give you a tighter spoken version.'));
      }
      if (data.coach_followup) {
        resultEl.appendChild(ce('p', 'zl-lv-note', data.coach_followup));
      }

      var actions = ce('div', 'zl-lv-actions');
      actions.appendChild(mkBtn('Ask Zivo to coach', 'zl-lv-btn-primary', 'Ask Zivo to coach my spoken answer', function () {
        var coachText = 'Coach my spoken answer. Prompt: "' + promptText + '". What I said: "' + transcript.slice(0, 1400) + '". Tell me what landed, what slipped, and give me a tighter spoken model answer.';
        if (modal) modal.close();
        vask(coachText);
      }));
      actions.appendChild(mkBtn('Replay your answer', 'zl-lv-btn', 'Hear my answer read back', function () {
        speakSeq++;
        stopAllSpeech();
        statusEl.textContent = 'Replaying your answer text.';
        speakText(transcript, { speed: 0.9 });
      }));
      actions.appendChild(mkBtn('Try again', 'zl-lv-btn-quiet', 'Try the speaking exam again', function () {
        startExam();
      }));
      actions.appendChild(mkBtn('Change prompt', 'zl-lv-btn-quiet', 'Change the prompt or timer', function () {
        resetSetup();
      }));
      resultEl.appendChild(actions);
    }
  }

  // ---------------------------------------------------------------------------
  // Half-Baked Questions: Jot a thought modal
  // ---------------------------------------------------------------------------
  function cleanJotLocal(text) {
    var t = String(text || '').replace(/\s+/g, ' ').trim();
    if (!t) return { question: '', suggestion: '' };
    var fillerLead = /^(?:(?:so|um+|uh+|erm+|er|ah|well|like|okay|ok|right|hmm+|basically|actually|honestly|i was wondering|i'm wondering|i wonder|can you|could you|i want to know|i wanted to ask|quick question)[\s,.-]+)+/i;
    var prev = '';
    while (prev !== t) {
      prev = t;
      t = t.replace(fillerLead, '').trim();
    }
    var sorted = FILLER_PHRASES.slice().sort(function (a, b) { return b.length - a.length; });
    for (var i = 0; i < sorted.length; i++) {
      var re = new RegExp('(^|[\\s,])' + escapeRegExp(sorted[i]) + '(?=[\\s,?.!]|$)[\\s,]*', 'gi');
      t = t.replace(re, '$1');
    }
    t = t.replace(/\s+/g, ' ').replace(/\s+([?.!,])/g, '$1').replace(/^[,;\s]+|[,;\s]+$/g, '').trim();
    if (!t) return { question: '', suggestion: '' };
    var q = t.charAt(0).toUpperCase() + t.slice(1);
    if (!/[?.!]$/.test(q)) q += '?';
    else if (/[.!]$/.test(q)) q = q.slice(0, -1) + '?';
    return {
      question: q,
      suggestion: 'Ask it just like this. Zivo will start from what you already know and give one small check before the full answer.'
    };
  }

  function openJot() {
    var alive = true;
    var modal = null;
    var sr = null;
    var cloudRec = null;
    var listening = false;
    var token = 0;
    var speakSeq = 0;

    var panel = ce('div', 'zl-jot');
    panel.appendChild(ce('p', 'zl-lv-note', 'Say the messy version. We will tidy it into one clear question, keep your memo, and hand it to Zivo when you are ready.'));

    var inputWrap = ce('div', 'zl-jot-input-wrap');
    inputWrap.appendChild(ce('div', 'zl-lv-label', 'Your thought'));
    var inputEl = ce('textarea', 'zl-lv-textarea zl-jot-input');
    inputEl.rows = 3;
    inputEl.spellcheck = false;
    inputEl.placeholder = 'Half-baked is fine. Say or type the question exactly as it popped into your head.';
    inputEl.setAttribute('aria-label', 'Your half-baked thought');
    inputWrap.appendChild(inputEl);
    var controls = ce('div', 'zl-lv-actions');
    var recBtn = mkBtn('Record a thought', 'zl-lv-btn zl-jot-rec', 'Record your half-baked thought', function () { toggleRec(); });
    recBtn.setAttribute('aria-pressed', 'false');
    var cleanBtn = mkBtn('Clean it up', 'zl-lv-btn-primary', 'Turn my thought into a clear question', function () { cleanIt(); });
    controls.appendChild(recBtn);
    controls.appendChild(cleanBtn);
    inputWrap.appendChild(controls);
    var recNote = ce('p', 'zl-lv-status', '');
    recNote.setAttribute('role', 'status');
    recNote.setAttribute('aria-live', 'polite');
    inputWrap.appendChild(recNote);
    if (!canRecognize() && !canCloudRecord()) {
      recBtn.hidden = true;
      recNote.textContent = 'Speech and microphone recording are not available in this browser, so type your thought instead.';
    } else if (!canRecognize()) {
      recNote.textContent = 'Record your thought for on-device transcription, or type it.';
    }
    panel.appendChild(inputWrap);

    var resultEl = ce('div', 'zl-jot-result');
    resultEl.hidden = true;
    panel.appendChild(resultEl);

    modal = openVoiceModal({
      title: 'Jot a Thought',
      kicker: 'Half-Baked Questions',
      wide: false,
      body: panel,
      onClose: cleanup
    });

    function cleanup() {
      alive = false;
      token++;
      speakSeq++;
      stopRec(true);
      stopAllSpeech();
    }

    function syncRecUi() {
      recBtn.textContent = listening ? 'Stop recording' : 'Record a thought';
      recBtn.setAttribute('aria-pressed', listening ? 'true' : 'false');
      recBtn.classList.toggle('is-recording', listening);
    }

    function stopRec(silent) {
      if (cloudRec) {
        var cr = cloudRec;
        cloudRec = null;
        if (silent) cr.cancel(); else cr.stop();
        listening = false;
        if (!silent) syncRecUi();
        return;
      }
      var r = sr;
      sr = null;
      if (!r) { listening = false; if (!silent) syncRecUi(); return; }
      if (silent) {
        try { r.onresult = null; r.onerror = null; r.onend = null; } catch (e) {}
      }
      try { r.stop(); } catch (e) { try { r.abort(); } catch (e2) {} }
      listening = false;
      if (!silent) syncRecUi();
    }

    function startRec() {
      if (!alive) return;
      if (!canRecognize()) {
        if (canCloudRecord()) {
          stopAllSpeech();
          var cloudBase2 = inputEl.value.trim();
          cloudRec = startCloudRec({
            lang: evidenceLang(),
            onDone: function (text) {
              cloudRec = null;
              if (!alive) return;
              inputEl.value = (cloudBase2 + ' ' + text).replace(/\s+/g, ' ').trim();
              recNote.textContent = 'Recorded. Tidying it up...';
              listening = false;
              syncRecUi();
              cleanIt();
            },
            onError: function (err) {
              cloudRec = null;
              if (!alive) return;
              listening = false;
              syncRecUi();
              recNote.textContent = 'Could not capture that recording (' + String((err && err.message) || 'microphone') + '). Try again or type your thought.';
            }
          });
          if (cloudRec) {
            listening = true;
            syncRecUi();
            recNote.textContent = 'Recording... ramble away, then press Stop.';
            return;
          }
        }
        recNote.textContent = 'Speech and microphone recording are not available here. Type your thought instead.';
        return;
      }
      stopAllSpeech();
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      var r = null;
      try {
        r = new Rec();
        r.continuous = true;
        r.interimResults = true;
        r.lang = evidenceLang();
        r.maxAlternatives = 1;
      } catch (e) {
        recNote.textContent = 'Could not start speech recognition. Type your thought instead.';
        return;
      }
      sr = r;
      listening = true;
      syncRecUi();
      var base = inputEl.value.trim();
      r.onstart = function () {
        if (sr !== r) return;
        recNote.textContent = 'Listening... ramble away, then pause or press Stop.';
        syncRecUi();
      };
      r.onresult = function (ev) {
        if (sr !== r) return;
        var finals = '';
        var interim = '';
        try {
          for (var i = 0; i < ev.results.length; i++) {
            var res = ev.results[i];
            if (!res || !res[0]) continue;
            if (res.isFinal) finals += ' ' + res[0].transcript;
            else interim += ' ' + res[0].transcript;
          }
        } catch (e) { return; }
        inputEl.value = (base + ' ' + finals + ' ' + interim).replace(/\s+/g, ' ').trim();
      };
      r.onerror = function (ev) {
        if (sr !== r) return;
        var code = (ev && ev.error) ? String(ev.error) : '';
        if (code === 'no-speech') return;
        if (code === 'not-allowed' || code === 'service-not-allowed') {
          recNote.textContent = 'Microphone access is blocked. Type your thought instead.';
        } else {
          recNote.textContent = 'Could not hear that clearly. Try again or type your thought.';
        }
      };
      r.onend = function () {
        if (sr !== r) return;
        sr = null;
        listening = false;
        syncRecUi();
        if (!alive) return;
        if (inputEl.value.trim()) {
          recNote.textContent = 'Recorded. Tidying it up...';
          cleanIt();
        } else {
          recNote.textContent = 'No words captured. Try again or type your thought.';
        }
      };
      try {
        r.start();
        recNote.textContent = 'Starting the microphone...';
      } catch (e) {
        sr = null;
        listening = false;
        syncRecUi();
        recNote.textContent = 'Could not start the microphone. Type your thought instead.';
      }
    }

    function toggleRec() {
      if (listening) stopRec(false);
      else startRec();
    }

    function cleanIt() {
      if (!alive) return;
      if (sr || cloudRec) stopRec(true);
      var text = inputEl.value.replace(/\s+/g, ' ').trim();
      if (!text) {
        recNote.textContent = 'Record or type a thought first.';
        try { inputEl.focus(); } catch (e) {}
        return;
      }
      cleanBtn.disabled = true;
      recNote.textContent = 'Tidying your thought...';
      token++;
      var my = token;
      vapi('jot_clean', { text: text }).then(function (res) {
        if (!alive || my !== token) return;
        cleanBtn.disabled = false;
        res = (res && typeof res === 'object') ? res : {};
        var original = String(res.original || text).trim() || text;
        var question = String(res.question || '').trim();
        var suggestion = String(res.suggestion || '').trim();
        if (!question) {
          var local = cleanJotLocal(original);
          question = local.question || original;
          if (!suggestion) suggestion = local.suggestion;
        }
        renderJot(original, question, suggestion);
      });
    }

    function renderJot(original, question, suggestion) {
      var memoPlaying = false;
      var memoSeq = 0;
      talkReset();
      inputWrap.hidden = true;
      resultEl.hidden = false;
      clearNode(resultEl);
      recNote.textContent = '';
      var card = ce('div', 'zl-lv-card zl-jot-card');
      card.appendChild(ce('div', 'zl-lv-kicker', 'Your clean question'));
      card.appendChild(ce('p', 'zl-jot-question', question));
      if (suggestion) card.appendChild(ce('p', 'zl-lv-note', suggestion));
      card.appendChild(ce('div', 'zl-lv-label', 'Your original memo'));
      card.appendChild(ce('p', 'zl-jot-memo', truncateText(original, 420)));
      var actions = ce('div', 'zl-lv-actions');
      actions.appendChild(mkBtn('Ask this', 'zl-lv-btn-primary', 'Ask Zivo this cleaned question', function () {
        if (modal) modal.close();
        vask(question);
      }));
      var replayBtn = mkBtn('Play my memo', 'zl-lv-btn', 'Hear your original memo', function () { toggleMemo(); });
      actions.appendChild(replayBtn);
      actions.appendChild(mkBtn('Edit thought', 'zl-lv-btn-quiet', 'Edit the original thought', function () {
        talkReset();
        resultEl.hidden = true;
        inputWrap.hidden = false;
        try { inputEl.focus({ preventScroll: true }); } catch (e) {}
      }));
      card.appendChild(actions);
      resultEl.appendChild(card);
      function talkReset() {
        memoSeq++;
        if (memoPlaying) {
          memoPlaying = false;
          replayBtn.textContent = 'Play my memo';
        }
      }
      function toggleMemo() {
        if (memoPlaying) {
          memoSeq++;
          memoPlaying = false;
          replayBtn.textContent = 'Play my memo';
          stopAllSpeech();
          return;
        }
        memoPlaying = true;
        replayBtn.textContent = 'Stop memo';
        var my = ++memoSeq;
        stopAllSpeech();
        speakText(original, { speed: 0.95 }).then(function () {
          if (!alive || my !== memoSeq) return;
          memoPlaying = false;
          replayBtn.textContent = 'Play my memo';
        });
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Hum-Built Mnemonics: hooks inside .zl-mnemonic cards
  // ---------------------------------------------------------------------------
  function mnemonicLinesFromCard(card) {
    var lines = [];
    var attr = card.getAttribute ? card.getAttribute('data-jingle') : '';
    if (attr) {
      try {
        var parsed = JSON.parse(attr);
        if (Array.isArray(parsed)) {
          for (var i = 0; i < parsed.length; i++) {
            var x = parsed[i];
            if (typeof x === 'string' && x.trim()) lines.push(x.trim());
            else if (x && typeof x.text === 'string' && x.text.trim()) lines.push(x.text.trim());
          }
        }
      } catch (e) {
        var bits = attr.split('|');
        for (var b = 0; b < bits.length; b++) if (bits[b].trim()) lines.push(bits[b].trim());
      }
    }
    if (!lines.length) {
      var els = card.querySelectorAll('.zl-mnemonic-line, .zl-jingle-line, [data-jingle-line], li');
      for (var j = 0; j < els.length; j++) {
        var t = String(els[j].getAttribute('data-line') || els[j].textContent || '').replace(/\s+/g, ' ').trim();
        if (t && t.length <= 240) lines.push(t);
      }
    }
    if (!lines.length) {
      lines = splitSentences(card.textContent || '').slice(0, 8);
    }
    var out = [];
    for (var k = 0; k < lines.length && out.length < 12; k++) {
      var clean = String(lines[k]).replace(/\s+/g, ' ').trim();
      if (clean) out.push(clean);
    }
    return out;
  }

  function mnemonicTerms(card, lines) {
    var explicit = card.getAttribute ? (card.getAttribute('data-terms') || card.getAttribute('data-jingle-terms')) : '';
    if (explicit) {
      try {
        var p = JSON.parse(explicit);
        if (Array.isArray(p)) {
          var arr = [];
          for (var i = 0; i < p.length && arr.length < 20; i++) if (String(p[i] || '').trim()) arr.push(String(p[i]).trim());
          if (arr.length) return arr;
        }
      } catch (e) {}
      var sp = explicit.split(/[,|]/);
      var arr2 = [];
      for (var s = 0; s < sp.length; s++) if (sp[s].trim()) arr2.push(sp[s].trim());
      if (arr2.length) return arr2.slice(0, 20);
    }
    // Prefer the scene item labels rendered by the visuals module when present.
    try {
      var itemEls = card.querySelectorAll('.zl-mnem-items .zl-mnem-chip, .zl-mnem-items button, .zl-mnem-items .zlv-chip');
      var labels = [];
      var seenLabel = {};
      for (var li = 0; li < itemEls.length && labels.length < 20; li++) {
        var lt = String(itemEls[li].textContent || '').replace(/^\s*\d+[.)]\s*/, '').replace(/\s+/g, ' ').trim();
        if (!lt || lt === '?') continue;
        var lk = lt.toLowerCase();
        if (seenLabel[lk]) continue;
        seenLabel[lk] = 1;
        labels.push(lt);
      }
      if (labels.length) return labels;
    } catch (e) {}
    var stop = {
      the: 1, a: 1, an: 1, and: 1, or: 1, of: 1, to: 1, in: 1, on: 1, at: 1, is: 1, are: 1, was: 1, were: 1, be: 1,
      it: 1, its: 1, that: 1, this: 1, for: 1, with: 1, as: 1, by: 1, from: 1, my: 1, your: 1, we: 1, they: 1, he: 1,
      she: 1, i: 1, you: 1, me: 1, us: 1, them: 1, then: 1, when: 1, where: 1, what: 1, who: 1, how: 1, why: 1, not: 1,
      no: 1, so: 1, but: 1, if: 1, all: 1, each: 1, every: 1, into: 1, than: 1, too: 1, very: 1, can: 1, will: 1, just: 1,
      has: 1, have: 1, had: 1, do: 1, does: 1, did: 1, up: 1, down: 1, out: 1, off: 1, over: 1, under: 1, again: 1, one: 1, two: 1
    };
    var counts = {};
    var order = [];
    var words = wordsOf(lines.join(' '));
    for (var w = 0; w < words.length; w++) {
      var word = words[w];
      if (word.length < 3 || stop[word]) continue;
      if (!counts[word]) { counts[word] = 0; order.push(word); }
      counts[word]++;
    }
    order.sort(function (a, b) { return counts[b] - counts[a] || (b.length - a.length); });
    return order.slice(0, 6);
  }

  function localMnemonicCheck(terms, said) {
    var norm = ' ' + normHeard(said) + ' ';
    var covered = [];
    var missed = [];
    for (var i = 0; i < terms.length; i++) {
      var term = String(terms[i] || '').trim();
      if (!term) continue;
      var t = normHeard(term);
      var ok = !!t && norm.indexOf(' ' + t + ' ') >= 0;
      if (!ok && t) {
        var parts = t.split(' ').filter(Boolean);
        if (parts.length > 1) {
          var allFound = true;
          for (var p = 0; p < parts.length; p++) {
            if (parts[p].length >= 4 && norm.indexOf(parts[p].slice(0, Math.max(4, parts[p].length - 2))) < 0) { allFound = false; break; }
          }
          ok = allFound;
        } else if (t.length >= 5) {
          ok = norm.indexOf(' ' + t.slice(0, Math.max(4, t.length - 2))) >= 0;
        }
      }
      if (ok) covered.push(term);
      else missed.push(term);
    }
    var total = covered.length + missed.length;
    return { score: total ? Math.round(covered.length / total * 100) : 0, covered: covered, missed: missed };
  }

  function normalizeMnemonicCheck(res, terms, said) {
    res = (res && typeof res === 'object') ? res : {};
    var local = localMnemonicCheck(terms, said);
    var covered = local.covered;
    var missed = local.missed;
    if (Array.isArray(res.covered)) {
      covered = [];
      for (var i = 0; i < res.covered.length; i++) if (String(res.covered[i] || '').trim()) covered.push(String(res.covered[i]).trim());
    }
    if (Array.isArray(res.missed)) {
      missed = [];
      for (var j = 0; j < res.missed.length; j++) if (String(res.missed[j] || '').trim()) missed.push(String(res.missed[j]).trim());
    }
    var score = (res.score === null || res.score === undefined) ? NaN : numberOr(res.score, NaN);
    if (!isFinite(score)) score = local.score;
    if (isFinite(score) && score > 0 && score <= 1 && score !== 1) score = score * 100;
    score = Math.max(0, Math.min(100, Math.round(score)));
    return { score: score, covered: covered, missed: missed };
  }

  function enhanceMnemonicCard(card) {
    if (!card || card.nodeType !== 1) return;
    if (card.getAttribute('data-zlv-mnem') === '1') return;
    card.setAttribute('data-zlv-mnem', '1');
    var lines = mnemonicLinesFromCard(card);
    if (!lines.length) return;
    var terms = mnemonicTerms(card, lines);
    var existingLineEls = card.querySelectorAll('.zl-mnemonic-line, .zl-jingle-line, [data-jingle-line], .zl-mnemonic-item');

    var block = ce('div', 'zl-mnem-voice');
    var actions = ce('div', 'zl-mnem-actions');
    var hearBtn = mkBtn('Hear jingle', 'zl-mnem-btn', 'Hear the memory jingle line by line', function () { onHear(); });
    hearBtn.setAttribute('aria-pressed', 'false');
    var singBtn = mkBtn('Sing it back', 'zl-mnem-btn', 'Sing or say the jingle back to check it', function () { onSing(); });
    actions.appendChild(hearBtn);
    actions.appendChild(singBtn);
    block.appendChild(actions);

    var linesBox = ce('div', 'zl-mnem-lines');
    linesBox.hidden = true;
    var lineSpans = [];
    for (var i = 0; i < lines.length; i++) {
      var span = ce('div', 'zl-mnem-line', lines[i]);
      lineSpans.push(span);
      linesBox.appendChild(span);
    }
    block.appendChild(linesBox);

    var singBox = ce('div', 'zl-mnem-sing');
    singBox.hidden = true;
    var singRecBtn = null;
    if (canRecognize() || canCloudRecord()) {
      singRecBtn = mkBtn('Record sing-back', 'zl-mnem-rec', 'Record your sing-back', function () { toggleSingRec(); });
      singRecBtn.setAttribute('aria-pressed', 'false');
      singBox.appendChild(singRecBtn);
    }
    var saidEl = ce('textarea', 'zl-lv-textarea zl-mnem-said');
    saidEl.rows = 2;
    saidEl.spellcheck = false;
    saidEl.setAttribute('aria-label', 'What you sang back');
    saidEl.placeholder = (canRecognize() || canCloudRecord()) ? 'Record, or type what you sang back.' : 'Speech recognition is not available here, so type what you sang back.';
    singBox.appendChild(saidEl);
    var singActions = ce('div', 'zl-mnem-actions');
    var checkBtn = mkBtn('Check my sing-back', 'zl-lv-btn-primary zl-mnem-check', 'Check my sing-back against the jingle', function () { onCheck(); });
    singActions.appendChild(checkBtn);
    singBox.appendChild(singActions);
    block.appendChild(singBox);

    var statusEl = ce('div', 'zl-lv-status zl-mnem-status', '');
    statusEl.setAttribute('role', 'status');
    statusEl.setAttribute('aria-live', 'polite');
    block.appendChild(statusEl);

    var resultEl = ce('div', 'zl-mnem-result');
    resultEl.hidden = true;
    block.appendChild(resultEl);

    card.appendChild(block);

    var seq = 0;
    var playing = false;
    var recSr = null;
    var recCloud = null;
    var listening = false;
    var checkSeq = 0;

    function setPlaying(on) {
      playing = !!on;
      hearBtn.textContent = playing ? 'Stop jingle' : 'Hear jingle';
      hearBtn.setAttribute('aria-pressed', playing ? 'true' : 'false');
    }

    function clearLit() {
      for (var a = 0; a < lineSpans.length; a++) lineSpans[a].classList.remove('is-lit');
      for (var b = 0; b < existingLineEls.length; b++) existingLineEls[b].classList.remove('zl-lit');
    }

    function lit(i) {
      for (var a = 0; a < lineSpans.length; a++) lineSpans[a].classList.toggle('is-lit', a === i);
      for (var b = 0; b < existingLineEls.length; b++) existingLineEls[b].classList.toggle('zl-lit', b === i);
    }

    function onHear() {
      if (!card.isConnected) { setPlaying(false); return; }
      if (playing) {
        seq++;
        stopAllSpeech();
        clearLit();
        setPlaying(false);
        statusEl.textContent = 'Jingle stopped.';
        return;
      }
      seq++;
      var my = seq;
      stopAllSpeech();
      linesBox.hidden = false;
      setPlaying(true);
      statusEl.textContent = 'Playing the jingle line by line.';
      var idx = 0;
      function step() {
        if (my !== seq || !card.isConnected) { if (my === seq) setPlaying(false); return; }
        if (idx >= lines.length) {
          clearLit();
          setPlaying(false);
          statusEl.textContent = 'Jingle complete. Now try Sing it back.';
          return;
        }
        lit(idx);
        var lineText = lines[idx++];
        speakText(lineText, { speed: 0.95 }).then(function () {
          if (my !== seq) return;
          setTimeout(function () { if (my === seq) step(); }, 180);
        });
      }
      step();
    }

    function onSing() {
      singBox.hidden = !singBox.hidden;
      if (!singBox.hidden) {
        statusEl.textContent = canRecognize()
          ? 'Record or type what you sang, then check it.'
          : 'Type what you sang, then check it.';
        try { saidEl.focus({ preventScroll: true }); } catch (e) {}
      }
    }

    function stopSingRec(silent) {
      if (recCloud) {
        var cc = recCloud;
        recCloud = null;
        if (silent) cc.cancel(); else cc.stop();
        listening = false;
        if (singRecBtn) {
          singRecBtn.textContent = 'Record sing-back';
          singRecBtn.setAttribute('aria-pressed', 'false');
          singRecBtn.classList.remove('is-recording');
        }
        return;
      }
      var r = recSr;
      recSr = null;
      if (!r) { listening = false; return; }
      if (silent) {
        try { r.onresult = null; r.onerror = null; r.onend = null; } catch (e) {}
      }
      try { r.stop(); } catch (e) { try { r.abort(); } catch (e2) {} }
      listening = false;
      if (singRecBtn) {
        singRecBtn.textContent = 'Record sing-back';
        singRecBtn.setAttribute('aria-pressed', 'false');
        singRecBtn.classList.remove('is-recording');
      }
    }

    function toggleSingRec() {
      if (!singRecBtn) return;
      if (listening) { stopSingRec(false); return; }
      if (!canRecognize()) {
        if (canCloudRecord()) {
          stopAllSpeech();
          seq++;
          if (playing) setPlaying(false);
          clearLit();
          var cloudBaseSaid = saidEl.value.trim();
          recCloud = startCloudRec({
            lang: evidenceLang(),
            onDone: function (text) {
              recCloud = null;
              if (!card.isConnected) return;
              saidEl.value = (cloudBaseSaid + ' ' + text).replace(/\s+/g, ' ').trim();
              listening = false;
              if (singRecBtn) {
                singRecBtn.textContent = 'Record sing-back';
                singRecBtn.setAttribute('aria-pressed', 'false');
                singRecBtn.classList.remove('is-recording');
              }
              statusEl.textContent = 'Checking your sing-back...';
              onCheck();
            },
            onError: function (err) {
              recCloud = null;
              listening = false;
              if (singRecBtn) {
                singRecBtn.textContent = 'Record sing-back';
                singRecBtn.setAttribute('aria-pressed', 'false');
                singRecBtn.classList.remove('is-recording');
              }
              statusEl.textContent = 'Could not capture that recording (' + String((err && err.message) || 'microphone') + '). Type what you sang instead.';
            }
          });
          if (recCloud) {
            listening = true;
            singRecBtn.textContent = 'Stop recording';
            singRecBtn.setAttribute('aria-pressed', 'true');
            singRecBtn.classList.add('is-recording');
            statusEl.textContent = 'Recording... sing it back, then press Stop.';
            return;
          }
        }
        statusEl.textContent = 'Speech and microphone recording are not available. Type what you sang instead.';
        return;
      }
      stopAllSpeech();
      seq++;
      if (playing) setPlaying(false);
      clearLit();
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      var r = null;
      try {
        r = new Rec();
        r.continuous = true;
        r.interimResults = true;
        r.lang = evidenceLang();
        r.maxAlternatives = 1;
      } catch (e) {
        statusEl.textContent = 'Could not start the microphone. Type what you sang instead.';
        return;
      }
      recSr = r;
      listening = true;
      singRecBtn.textContent = 'Stop recording';
      singRecBtn.setAttribute('aria-pressed', 'true');
      singRecBtn.classList.add('is-recording');
      var base = saidEl.value.trim();
      r.onresult = function (ev) {
        if (recSr !== r) return;
        var finals = '';
        var interim = '';
        try {
          for (var a = 0; a < ev.results.length; a++) {
            var res = ev.results[a];
            if (!res || !res[0]) continue;
            if (res.isFinal) finals += ' ' + res[0].transcript;
            else interim += ' ' + res[0].transcript;
          }
        } catch (e) { return; }
        saidEl.value = (base + ' ' + finals + ' ' + interim).replace(/\s+/g, ' ').trim();
      };
      r.onerror = function (ev) {
        if (recSr !== r) return;
        var code = (ev && ev.error) ? String(ev.error) : '';
        if (code === 'no-speech') return;
        if (code === 'not-allowed' || code === 'service-not-allowed') {
          statusEl.textContent = 'Microphone access is blocked. Type what you sang instead.';
        }
      };
      r.onend = function () {
        if (recSr !== r) return;
        stopSingRec(false);
        if (saidEl.value.trim()) {
          statusEl.textContent = 'Checking your sing-back...';
          onCheck();
        } else {
          statusEl.textContent = 'No words captured. Try again or type what you sang.';
        }
      };
      try {
        r.start();
        statusEl.textContent = 'Listening... sing it back, then pause or press Stop.';
      } catch (e) {
        stopSingRec(true);
        statusEl.textContent = 'Could not start the microphone. Type what you sang instead.';
      }
    }

    function onCheck() {
      var heard = saidEl.value.replace(/\s+/g, ' ').trim();
      if (!heard) {
        statusEl.textContent = 'Record or type what you sang first.';
        try { saidEl.focus(); } catch (e) {}
        return;
      }
      checkSeq++;
      var my = checkSeq;
      statusEl.textContent = 'Checking your sing-back...';
      vapi('mnemonic_check', { terms: terms, said: heard }).then(function (res) {
        if (my !== checkSeq || !card.isConnected) return;
        var data = normalizeMnemonicCheck(res, terms, heard);
        clearNode(resultEl);
        resultEl.hidden = false;
        resultEl.appendChild(ce('div', 'zl-lv-label', 'Sing-back check'));
        var head = ce('div', 'zl-mnem-score', String(data.score) + '% of key ideas');
        resultEl.appendChild(head);
        var chips = ce('div', 'zl-mnem-chips');
        for (var c = 0; c < data.covered.length; c++) {
          chips.appendChild(ce('span', 'zl-mnem-result-chip is-ok', data.covered[c]));
        }
        for (var m = 0; m < data.missed.length; m++) {
          chips.appendChild(ce('span', 'zl-mnem-result-chip is-miss', data.missed[m]));
        }
        resultEl.appendChild(chips);
        statusEl.textContent = data.missed.length
          ? 'Missed ideas are marked. Hear the jingle again and retry.'
          : 'Every key idea landed. Try it once more without looking.';
      });
    }
  }

  function enhanceMnemonics(root) {
    var scope = (root && root.nodeType === 1) ? root : document.getElementById('thread');
    if (!scope) return;
    var list = [];
    if (scope.matches && scope.matches(MNEM_SELECTOR)) list.push(scope);
    if (scope.querySelectorAll) {
      var found = scope.querySelectorAll(MNEM_SELECTOR);
      for (var i = 0; i < found.length; i++) list.push(found[i]);
    }
    for (var j = 0; j < list.length; j++) {
      var card = list[j];
      var nested = false;
      for (var k = 0; k < list.length; k++) {
        if (k !== j && list[k] !== card && list[k].contains(card)) { nested = true; break; }
      }
      if (nested) continue;
      try { enhanceMnemonicCard(card); } catch (e) {}
    }
  }

  // ---------------------------------------------------------------------------
  // Point-and-Speak: Walk me through it hook for diagrams
  // ---------------------------------------------------------------------------
  var walkStates = (typeof WeakMap !== 'undefined') ? new WeakMap() : null;
  var activeWalk = null;

  function stopActiveWalkthrough() {
    var a = activeWalk;
    activeWalk = null;
    if (!a) return;
    a.st.token++;
    stopAllSpeech();
    try { clearDiagramLabels(a.card); } catch (e) {}
    try {
      a.btn.textContent = 'Walk me through it';
      a.btn.classList.remove('is-playing');
      a.btn.setAttribute('aria-pressed', 'false');
    } catch (e) {}
    setWalkState(a.card, null);
  }

  function getWalkState(card) {
    if (walkStates) return walkStates.get(card) || null;
    return card._zlvWalk || null;
  }

  function setWalkState(card, st) {
    if (walkStates) {
      if (st) walkStates.set(card, st);
      else walkStates.delete(card);
    } else {
      card._zlvWalk = st || null;
    }
  }

  function diagramStepsFrom(card, lesson) {
    var steps = [];
    var maps = [];
    try {
      var vis = lesson && lesson.visual;
      if (vis && Array.isArray(vis.steps)) {
        for (var i = 0; i < vis.steps.length && steps.length < 20; i++) {
          var s = vis.steps[i];
          if (s && (s.label || s.detail)) {
            steps.push({ label: String(s.label || '').trim(), detail: String(s.detail || '').trim() });
          }
        }
      }
      if (vis && vis.hotspots && typeof vis.hotspots === 'object') maps.push(vis.hotspots);
      if (lesson && lesson.hotspots && typeof lesson.hotspots === 'object') maps.push(lesson.hotspots);
      if (!steps.length) {
        for (var m = 0; m < maps.length && !steps.length; m++) {
          var keys = Object.keys(maps[m]);
          for (var k = 0; k < keys.length && steps.length < 20; k++) {
            steps.push({ label: String(keys[k]).trim(), detail: String(maps[m][keys[k]] || '').trim() });
          }
        }
      }
    } catch (e) {}
    if (!steps.length) {
      var texts = card.querySelectorAll('svg text');
      var seen = {};
      for (var t = 0; t < texts.length && steps.length < 20; t++) {
        var label = String(texts[t].textContent || '').replace(/\s+/g, ' ').trim();
        if (!label || label.length > 80) continue;
        var key = label.toLowerCase();
        if (seen[key]) continue;
        seen[key] = 1;
        var detail = '';
        for (var a = 0; a < maps.length; a++) {
          if (maps[a][label]) { detail = String(maps[a][label]); break; }
        }
        steps.push({ label: label, detail: detail });
      }
    }
    return steps;
  }

  function clearDiagramLabels(card) {
    try {
      var lit = card.querySelectorAll('svg text.zl-lit');
      for (var i = 0; i < lit.length; i++) lit[i].classList.remove('zl-lit');
    } catch (e) {}
  }

  function highlightDiagramLabels(card, label) {
    try {
      var texts = card.querySelectorAll('svg text');
      var target = normHeard(label);
      for (var i = 0; i < texts.length; i++) {
        var t = normHeard(texts[i].textContent || '');
        var match = false;
        if (t && target) match = (t === target || target.indexOf(t) >= 0 || t.indexOf(target) >= 0);
        texts[i].classList.toggle('zl-lit', match);
      }
    } catch (e) {}
  }

  function toggleWalkthrough(card, btn, row, lesson) {
    var cur = getWalkState(card);
    if (cur) {
      stopActiveWalkthrough();
      return;
    }
    if (!lesson && row) {
      var zl = getZL();
      if (zl && typeof zl.lessonForRow === 'function') {
        try { lesson = zl.lessonForRow(row); } catch (e) {}
      }
    }
    var steps = diagramStepsFrom(card, lesson);
    if (!steps.length) {
      vtoast('No diagram steps found to walk through yet.');
      return;
    }
    stopActiveWalkthrough();
    stopAllSpeech();
    var st = { token: 0 };
    setWalkState(card, st);
    activeWalk = { card: card, btn: btn, st: st };
    btn.textContent = 'Stop walkthrough';
    btn.classList.add('is-playing');
    btn.setAttribute('aria-pressed', 'true');
    var idx = 0;
    function step() {
      if (getWalkState(card) !== st) return;
      if (!card.isConnected) {
        stopActiveWalkthrough();
        return;
      }
      if (idx >= steps.length) {
        activeWalk = null;
        clearDiagramLabels(card);
        btn.textContent = 'Walk me through it';
        btn.classList.remove('is-playing');
        btn.setAttribute('aria-pressed', 'false');
        setWalkState(card, null);
        return;
      }
      var s = steps[idx++];
      var text = [s.label, s.detail].filter(Boolean).join('. ');
      if (s.label) highlightDiagramLabels(card, s.label);
      try {
        var rect = card.getBoundingClientRect();
        if (rect.top < 64 || rect.bottom > window.innerHeight - 60) {
          card.scrollIntoView({ block: 'nearest', behavior: 'auto' });
        }
      } catch (e) {}
      speakText(text, { speed: 0.95 }).then(function () {
        if (getWalkState(card) !== st) return;
        setTimeout(function () { if (getWalkState(card) === st) step(); }, 240);
      });
    }
    step();
  }

  function enhanceWalkthroughs(root) {
    var scope = (root && root.nodeType === 1) ? root : document.getElementById('thread');
    if (!scope) return;
    var candidates = [];
    if (scope.matches && scope.matches(DIAGRAM_SELECTOR)) candidates.push(scope);
    if (scope.querySelectorAll) {
      var found = scope.querySelectorAll(DIAGRAM_SELECTOR);
      for (var i = 0; i < found.length; i++) candidates.push(found[i]);
    }
    for (var c = 0; c < candidates.length; c++) {
      var card = candidates[c];
      try {
        if (card.getAttribute('data-zlv-walk-init') === '1') continue;
        if (card.closest && card.closest(MNEM_SELECTOR)) continue;
        if (!(card.matches && card.matches('.diagram-card')) && card.querySelector && card.querySelector(MNEM_SELECTOR)) continue;
        if (card.querySelector('.zl-voice-walk-btn, .zl-walkthrough-btn, [data-zl-walkthrough], .zl-walk-btn, .zl-walk-me-btn')) {
          card.setAttribute('data-zlv-walk-init', '1');
          continue;
        }
        var btns = card.querySelectorAll('button');
        var dup = false;
        for (var b = 0; b < btns.length; b++) {
          if (/walk\s+me\s+through/i.test(btns[b].textContent || '')) { dup = true; break; }
        }
        if (dup) {
          card.setAttribute('data-zlv-walk-init', '1');
          continue;
        }
        var row = card.closest ? card.closest('.msg.ai') : null;
        var lesson = null;
        var zl = getZL();
        if (row && zl && typeof zl.lessonForRow === 'function') {
          try { lesson = zl.lessonForRow(row); } catch (e) {}
        }
        var hasSvg = !!card.querySelector('svg');
        var hasImage = !!card.querySelector('canvas, img');
        var hasSteps = !!(lesson && lesson.visual && Array.isArray(lesson.visual.steps) && lesson.visual.steps.length);
        if (!hasSvg && !hasImage && !hasSteps) continue;
        if (hasSvg && !hasSteps) {
          var svgTexts = card.querySelectorAll('svg text');
          var anyLabel = false;
          for (var t = 0; t < svgTexts.length; t++) {
            if ((svgTexts[t].textContent || '').trim()) { anyLabel = true; break; }
          }
          if (!anyLabel) continue;
        }
        card.setAttribute('data-zlv-walk-init', '1');
        var tools = ce('div', 'zl-walk-tools');
        var btn = mkBtn('Walk me through it', 'zl-voice-walk-btn', 'Walk me through this diagram step by step', function (ev) {
          if (ev && ev.preventDefault) ev.preventDefault();
          if (ev && ev.stopPropagation) ev.stopPropagation();
          toggleWalkthrough(card, btn, row, lesson);
        });
        btn.setAttribute('aria-pressed', 'false');
        tools.appendChild(btn);
        card.appendChild(tools);
      } catch (e) {}
    }
  }

  function walkLatestDiagram() {
    var cards = [];
    try {
      cards = document.querySelectorAll('#thread .diagram-card, #thread .zl-diagram, #thread .zl-diagram-card, #thread .zl-visual, #thread [data-zl-diagram]');
    } catch (e) {}
    var last = cards.length ? cards[cards.length - 1] : null;
    if (!last) {
      vtoast('No diagram found yet. Ask Zivo to draw one first.');
      return;
    }
    enhanceWalkthroughs(last);
    var btn = last.querySelector('.zl-voice-walk-btn');
    if (btn) { try { btn.click(); } catch (e) {} return; }
    var existing = last.querySelector('.zl-walkthrough-btn, [data-zl-walkthrough], .zl-walk-btn, .zl-walk-me-btn');
    if (existing) { try { existing.click(); } catch (e) {} return; }
    vtoast('That diagram has no labels to walk through yet.');
  }

  // ---------------------------------------------------------------------------
  // Thread observer, reply hooks and boot
  // ---------------------------------------------------------------------------
  function enhanceRow(row) {
    if (!row || row.nodeType !== 1) return;
    try { enhanceMnemonics(row); } catch (e) {}
    try { enhanceWalkthroughs(row); } catch (e) {}
  }

  function scanThreadNow() {
    var thread = document.getElementById('thread');
    if (!thread) return;
    try { enhanceMnemonics(thread); } catch (e) {}
    try { enhanceWalkthroughs(thread); } catch (e) {}
  }

  function queueScanNode(node) {
    if (!node || node.nodeType !== 1) return;
    if (V.pendingNodes.length < 80) V.pendingNodes.push(node);
    if (V.scanTimer) return;
    V.scanTimer = setTimeout(function () {
      V.scanTimer = 0;
      var nodes = V.pendingNodes;
      V.pendingNodes = [];
      for (var i = 0; i < nodes.length && i < 40; i++) {
        if (!nodes[i].isConnected) continue;
        var targets = [nodes[i]];
        try {
          var dc = nodes[i].closest ? nodes[i].closest(DIAGRAM_SELECTOR) : null;
          if (dc && targets.indexOf(dc) < 0) targets.push(dc);
          var mc = nodes[i].closest ? nodes[i].closest(MNEM_SELECTOR) : null;
          if (mc && targets.indexOf(mc) < 0) targets.push(mc);
        } catch (e) {}
        for (var t = 0; t < targets.length; t++) {
          try { enhanceMnemonics(targets[t]); } catch (e) {}
          try { enhanceWalkthroughs(targets[t]); } catch (e) {}
        }
      }
    }, 90);
  }

  function registerObserver() {
    var thread = document.getElementById('thread');
    if (!thread || V.observer || typeof MutationObserver === 'undefined') return;
    V.observer = new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) {
        var added = muts[i].addedNodes;
        if (!added) continue;
        for (var j = 0; j < added.length; j++) {
          if (added[j] && added[j].nodeType === 1) queueScanNode(added[j]);
        }
      }
    });
    V.observer.observe(thread, { childList: true, subtree: true });
    try {
      var bodyObs = new MutationObserver(function () { syncMountVisibility(); });
      bodyObs.observe(document.body, { attributes: true, attributeFilter: ['data-page'] });
    } catch (e) {}
  }

  function handleReply(row, opts) {
    if (!row || row.nodeType !== 1) return;
    try { queueScanNode(row); } catch (e) {}
    try { setTimeout(function () { enhanceRow(row); }, 220); } catch (e) {}
    try { Wait.onReply(row, opts); } catch (e) {}
  }

  function attachIfReady() {
    var zl = getZL();
    if (!zl || V.attached) return;
    if (typeof zl.onReply !== 'function' && typeof zl.api !== 'function' && typeof zl.openModal !== 'function') return;
    V.attached = true;
    V.attachedAt = Date.now();
    try { if (typeof zl.onReply === 'function') zl.onReply(handleReply); } catch (e) {}
    try { if (typeof zl.onState === 'function') zl.onState(onLearningState); } catch (e) {}
    try { if (zl.state) onLearningState(zl.state); } catch (e) {}
    initPrefsLocal(true);
    syncMountVisibility();
    scanThreadNow();
    exposeApi();
  }

  function exposeApi() {
    var api = window.ZivoVoice || {};
    api.speak = speakText;
    api.stop = stopAllSpeech;
    api.openShadowCoach = openShadowCoach;
    api.openWalkRecall = openWalkRecall;
    api.openRecap = openRecap;
    api.openSayExam = openSayExam;
    api.openJot = openJot;
    api.toggleWhisper = toggleWhisper;
    api.setWhisper = setWhisper;
    api.toggleThinkAloud = toggleThink;
    api.setThinkAloud = setThink;
    api.thinkActive = thinkActive;
    api.waitActive = waitActive;
    api.walkLatestDiagram = walkLatestDiagram;
    api.enhanceMnemonics = function () { enhanceMnemonics(document.getElementById('thread')); };
    api.enhanceRow = enhanceRow;
    api.strip = {
      isActive: function () { return !!Strip.active; },
      stop: stripStop
    };
    api.state = V;
    window.ZivoVoice = api;
  }

  function start() {
    if (V.launched) return;
    V.launched = true;
    installPlayAnswerWrap();
    if (!document.querySelector('.composer-wrap')) {
      V.startTries = (V.startTries || 0) + 1;
      if (V.startTries < 20) {
        V.launched = false;
        setTimeout(start, 300);
      }
      return;
    }
    ensureMount();
    initPrefsLocal(false);
    exposeApi();
    registerObserver();
    syncMountVisibility();
    scanThreadNow();
    document.addEventListener('zivo-learning-state', function (e) {
      try { onLearningState(e && e.detail); } catch (err) {}
    });
    document.addEventListener('zl-mnemonic-rendered', function (e) {
      try {
        var card = (e && e.detail) ? (e.detail.card || e.detail) : null;
        if (card && card.nodeType === 1) enhanceMnemonics(card);
      } catch (err) {}
    });
    document.addEventListener('zl-visuals-mounted', function (e) {
      try {
        if (e && e.detail && e.detail.row) enhanceRow(e.detail.row);
      } catch (err) {}
    });
    document.addEventListener('pointerdown', function (e) {
      try {
        var bar = V.el.bar;
        if (bar && bar.menu && !bar.menu.hidden && e.target && !(bar.wrap.contains(e.target))) closeVoiceMenu(false);
      } catch (err) {}
    }, true);
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      var bar = V.el.bar;
      if (bar && bar.menu && !bar.menu.hidden && !isModalOpen()) closeVoiceMenu(true);
    }, false);
    var inp = document.getElementById('input');
    if (inp) {
      inp.addEventListener('input', function () {
        if (Wait.holding && inp.value && inp.value.trim()) Wait.hide();
      });
    }
    var tries = 0;
    var iv = setInterval(function () {
      tries++;
      installPlayAnswerWrap();
      attachIfReady();
      if ((V.attached || tries > 40) && window.__zlvPlayAnswerWrapped) clearInterval(iv);
      if (tries > 80) clearInterval(iv);
    }, 250);
    try {
      setInterval(function () {
        if (!isTutorPage()) return;
        try { syncPrefsFromCore(); } catch (e) {}
      }, 1800);
    } catch (e) {}
    attachIfReady();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
