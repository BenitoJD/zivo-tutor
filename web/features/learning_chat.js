/* Zivo Learning Chat core module.
   Owns window.ZivoLearning plus the core learning UI (composer mode pill,
   lesson card, inline lesson cards and learning modals). The top Learning
   controls strip and session cards are intentionally not mounted.
   Additive and defensive: missing globals or endpoints degrade silently.
   ASCII only. Flat surfaces, Light and Dark through app CSS variables. */
(function () {
  'use strict';
  if (window.ZivoLearning && window.ZivoLearning.__zlInstalled) return;

  var ZL = { __zlInstalled: true };
  var MODES = ['explain', 'lesson', 'coach', 'quiz', 'homework', 'socratic', 'feynman', 'exam'];
  var MODE_LABELS = {
    explain: 'Explain', lesson: 'Guided lesson', coach: 'Coach me', quiz: 'Quiz me',
    homework: 'Homework help', socratic: 'Ask me step by step', feynman: 'Explain it simply', exam: 'Exam practice'
  };
  var MODE_SHORT = {
    explain: 'Explain', lesson: 'Lesson', coach: 'Coach', quiz: 'Quiz',
    homework: 'Homework', socratic: 'Socratic', feynman: 'Simple', exam: 'Exam'
  };
  var MODE_HINTS = {
    explain: 'Clear explanation first, then one quick check.',
    lesson: 'Teach first, check, then a short recall.',
    coach: 'You solve, I hint.',
    quiz: 'One question at a time. No answer dumping.',
    homework: 'You try first, I coach the next step.',
    socratic: 'I ask, you reason it out.',
    feynman: 'You explain it simply, I spot the gaps.',
    exam: 'Exam wording, mark scheme, timed practice.'
  };
  var STILL_FUZZY = [
    ['Story', 'Tell it as a short story with a beginning, middle and end, then give me one quick check.'],
    ['Picture', 'Describe or draw it as a simple picture I can see in my head, then give me one quick check.'],
    ['Counterexample', 'Give me a counterexample that shows where this idea stops working, then one quick check.'],
    ['Real world', 'Give me a real-world example I would meet this week, then one quick check.']
  ];
  var STUDY_TOOLS = [
    { kind: 'snap', label: 'Snap to teach', file: true, accept: 'image/*', prompt: 'Here is a photo of a problem. Read it, turn it into an editable problem card, then coach me: ask what I tried, give a hint ladder and let me work one step before showing anything.' },
    { kind: 'figure', label: 'Figure lens', file: true, accept: 'image/*', prompt: 'Look at this graph, chart or figure. Tell me what it shows, how to read the axes, units and scale, the key pattern and the trap, then ask me one question about it.' },
    { kind: 'page', label: 'Page to lesson', file: true, accept: 'image/*,application/pdf', prompt: 'This is a textbook page. Find the main idea and any figures, teach me a short mini-lesson and give me one quick check.' },
    { kind: 'ink', label: 'Ink to outline', file: false, accept: '', prompt: 'Open the whiteboard so I can write or sketch my working. Read it, organize it into an outline and flag the gaps.' },
    { kind: 'label', label: 'Label this diagram', file: false, accept: '', prompt: 'Quiz me by labelling this diagram: hide the labels, let me tap or type each part and score my first attempt.' },
    { kind: 'past_paper', label: 'Past paper to mock exam', file: true, accept: 'image/*,application/pdf', prompt: 'Here is a past paper. Extract the questions, marks and topics, hide the answers and run me through a short timed mock exam in chat.' },
    { kind: 'syllabus', label: 'Syllabus to study set', file: true, accept: 'image/*,application/pdf,.txt,.md', prompt: 'Here is my syllabus or course outline. Extract the modules, weightings and key topics into a study set, then suggest the best first lesson.' },
    { kind: 'lecture', label: 'Lecture reel', file: false, accept: '', prompt: 'Help me turn this lecture or long explanation into a 3-minute highlight reel: tag the load-bearing ideas, chapter them and add one quick check.' },
    { kind: 'whiteboard', label: 'Whiteboard', file: false, accept: '', prompt: 'Open the whiteboard so I can sketch my working. Then read it, circle the exact step where my reasoning breaks and ask me one next-step question.' }
  ];
  var BODY_MODES = [
    ['straight_talk', 'mode-straight'],
    ['focus_lane', 'mode-focus-lane'],
    ['thread_torch', 'mode-thread-torch'],
    ['fair_check', 'mode-fair-check'],
    ['switch_path', 'mode-switch-path'],
    ['kids_mode', 'mode-kids'],
    ['call_mode', 'mode-call'],
    ['whisper_mode', 'mode-whisper']
  ];
  var PREF_TOGGLES = [
    ['straight_talk', 'Straight talk', 'Short literal sentences and numbered points.'],
    ['focus_lane', 'Focus lane', 'One micro-task at a time with a time budget.'],
    ['thread_torch', 'Thread torch', 'Screen-reader-first reply navigation.'],
    ['fair_check', 'Fair check', 'Read-aloud checks, narrow to two choices, untimed.'],
    ['switch_path', 'Switch path', 'Scanning highlight for switch or sip-and-puff use.'],
    ['kids_mode', 'Kids mode', 'Short playful turns, no links or uploads.'],
    ['call_mode', 'Call mode', 'Large call layout for older learners.'],
    ['whisper_mode', 'Whisper class', 'Quiet voice session with captions.'],
    ['heard_confirm', 'Heard That Right?', 'Show an editable "Here is what I heard" card before a voice message is sent.'],
    ['think_aloud', 'Think-aloud wait time', 'In Socratic voice turns, hold a patient listening pause before any hint.']
  ];

  var state = {};
  var prefs = {};
  var stateLoaded = false;
  var stateSeqReq = 0;
  var uidSeq = 0;
  var lastSid = '';
  var popoverEl = null;
  var popoverAnchor = null;
  var modalCtx = null;
  var audioEl = null;
  var speakCounter = 0;
  var currentSpeakResolve = null;
  var observers = [];
  var handlers = { reply: [], state: [] };
  var ui = {
    block: null,
    blockIndex: 0,
    threeEdit: false,
    threeDismissed: false,
    roughKey: '',
    roughChoice: '',
    roughTimer: 0,
    energyOpen: false,
    callDue: null,
    callDismissed: false,
    lastHash: '',
    postcardShown: '',
    swapShown: '',
    settingsOpen: false
  };

  /* -- Small helpers -------------------------------------------------- */
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function uid(prefix) {
    uidSeq += 1;
    return 'zl-' + String(prefix || 'id').replace(/[^A-Za-z0-9_-]/g, '') + '-' + uidSeq + '-' + Math.random().toString(36).slice(2, 7);
  }
  function plain(text) {
    var s = String(text == null ? '' : text);
    s = s.replace(/\[\[\/?LESSON\]\]/g, ' ');
    s = s.replace(/```[\s\S]*?```/g, ' ');
    s = s.replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1');
    s = s.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
    s = s.replace(/[*_`#>~]+/g, '');
    s = s.replace(/[ \t]+/g, ' ').replace(/\s*\n\s*/g, ' ').trim();
    return s;
  }
  function btn(label, cls, onClick, attrs) {
    var b = el('button', cls || 'zl-btn', label);
    b.type = 'button';
    if (typeof onClick === 'function') {
      b.addEventListener('click', function (ev) {
        try { onClick(ev, b); } catch (e) {}
      });
    }
    if (attrs && typeof attrs === 'object') {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === undefined || v === null || v === false) return;
        if (k === 'ariaLabel') b.setAttribute('aria-label', String(v));
        else if (k === 'text') b.textContent = String(v);
        else if (k === 'className') b.className = String(v);
        else if (k === 'disabled') b.disabled = !!v;
        else if (k === 'hidden') b.hidden = !!v;
        else if (k === 'id') b.id = String(v);
        else if (k === 'title') b.title = String(v);
        else if (k === 'role') b.setAttribute('role', String(v));
        else if (k === 'tabIndex') b.tabIndex = Number(v);
        else if (/^aria[A-Z]/.test(k)) b.setAttribute('aria-' + k.slice(4).replace(/[A-Z]/g, function (c) { return '-' + c.toLowerCase(); }), String(v));
        else if (/^data[A-Z]/.test(k)) b.setAttribute('data-' + k.slice(4).replace(/[A-Z]/g, function (c) { return '-' + c.toLowerCase(); }), String(v));
        else b.setAttribute(k, String(v));
      });
    }
    return b;
  }
  function clamp(n, lo, hi) { return Math.max(lo, Math.min(hi, n)); }
  function safeText(v, max) {
    if (v === undefined || v === null) return '';
    var s = String(v);
    return max ? s.slice(0, max) : s;
  }
  function pickObj(o, keys) {
    if (!o || typeof o !== 'object') return null;
    for (var i = 0; i < keys.length; i++) {
      if (o[keys[i]] !== undefined && o[keys[i]] !== null) return o[keys[i]];
    }
    return null;
  }
  function asArray(v) { return Array.isArray(v) ? v : []; }
  function splitSentences(text) {
    var s = String(text || '').replace(/\s+/g, ' ').trim();
    var parts = s.match(/[^.!?]+[.!?]*/g) || [s];
    return parts.map(function (p) { return p.trim(); }).filter(Boolean);
  }
  function toInt(v, dflt) { var n = parseInt(v, 10); return isNaN(n) ? dflt : n; }
  function isTutorPage() {
    try {
      var p = document.body && document.body.dataset ? document.body.dataset.page : '';
      return !p || p === 'tutor';
    } catch (e) { return true; }
  }
  function sid() {
    try { if (typeof sessionId === 'string' && sessionId) return sessionId; } catch (e) {}
    try { if (window.sessionId && typeof window.sessionId === 'string') return window.sessionId; } catch (e) {}
    return '';
  }
  function thread() { return document.getElementById('thread'); }
  function composerInput() { return document.getElementById('input'); }
  function composerWrap() { return document.querySelector('.composer-wrap'); }
  function composerEl() { return document.querySelector('.composer'); }
  function toast(msg) {
    var s = String(msg == null ? '' : msg).trim();
    if (!s) return;
    try { if (typeof window.toast === 'function') { window.toast(s); return; } } catch (e) {}
    var t = document.getElementById('zl-toast-fallback');
    if (!t) {
      t = el('div', 'zl-toast-fallback');
      t.id = 'zl-toast-fallback';
      t.setAttribute('role', 'status');
      t.setAttribute('aria-live', 'polite');
      document.body.appendChild(t);
    }
    t.textContent = s;
    t.classList.add('is-show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { t.classList.remove('is-show'); }, 3200);
  }
  function copyText(text) {
    var s = String(text == null ? '' : text);
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(s).then(function () { toast('Copied'); }, function () { fallbackCopy(s); });
        return;
      }
    } catch (e) {}
    fallbackCopy(s);
  }
  function fallbackCopy(s) {
    try {
      var ta = el('textarea', 'zl-sr');
      ta.value = s; ta.setAttribute('readonly', 'readonly');
      document.body.appendChild(ta); ta.select();
      var ok = document.execCommand && document.execCommand('copy');
      document.body.removeChild(ta);
      toast(ok ? 'Copied' : 'Copy failed. Select the text and copy it.');
    } catch (e) { toast('Copy failed. Select the text and copy it.'); }
  }
  function absLink(link) {
    var s = String(link || '');
    if (!s) return '';
    try {
      if (/^https?:\/\//i.test(s)) return s;
      if (s.charAt(0) === '#') return location.origin + location.pathname + location.search + s;
      if (s.charAt(0) === '/') return location.origin + s;
      return location.origin + location.pathname + location.search + '#zl-swap=' + encodeURIComponent(s);
    } catch (e) { return s; }
  }
  function errText(d, fallback) {
    if (d && d.error) return String(d.error).slice(0, 240);
    return String(fallback || 'Something went wrong. Try again.');
  }
  function styleCss() {
    try {
      if (document.getElementById('zl-style-link') || document.getElementById('zl-learning-chat-css')) return;
      var links = document.querySelectorAll('link[rel="stylesheet"]');
      for (var i = 0; i < links.length; i++) {
        var href = links[i].getAttribute('href') || '';
        if (href.indexOf('learning_chat.css') >= 0) return;
      }
      var link = document.createElement('link');
      link.id = 'zl-style-link';
      link.rel = 'stylesheet';
      link.href = '/features/learning_chat.css';
      (document.head || document.documentElement).appendChild(link);
    } catch (e) {}
  }

  /* -- State / API core ----------------------------------------------- */
  function applyBodyModes(p) {
    try {
      if (!document.body) return;
      p = (p && typeof p === 'object') ? p : {};
      for (var i = 0; i < BODY_MODES.length; i++) {
        document.body.classList.toggle(BODY_MODES[i][1], !!p[BODY_MODES[i][0]]);
      }
      document.body.classList.toggle('mode-autopilot', !!(p.autopilot && (p.autopilot.enabled !== false) && (p.autopilot.style || p.autopilot.active_style || p.autopilot.auto)));
    } catch (e) {}
  }
  function setState(next) {
    state = (next && typeof next === 'object') ? next : {};
    if (state.prefs && typeof state.prefs === 'object') prefs = state.prefs;
    ZL.state = state;
    ZL.prefs = prefs;
    applyBodyModes(prefs);
  }
  function notifyState() {
    try { document.dispatchEvent(new CustomEvent('zivo-learning-state', { detail: state })); } catch (e) {}
    var list = handlers.state.slice();
    for (var i = 0; i < list.length; i++) {
      try { list[i](state); } catch (e) {}
    }
  }
  function refreshState() {
    var mySid = sid();
    if (!mySid) return Promise.resolve(state);
    var req = ++stateSeqReq;
    return fetch('/api/learning/state?session_id=' + encodeURIComponent(mySid), { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) {
        if (req !== stateSeqReq) return state;
        if (!d || typeof d !== 'object' || d.ok === false || !d.state || typeof d.state !== 'object') return state;
        var next = d.state;
        if (d.lessons && typeof d.lessons === 'object') next.lessons = d.lessons;
        setState(next);
        stateLoaded = true;
        lastSid = mySid;
        notifyState();
        renderAll();
        return state;
      })
      .catch(function () { return state; });
  }
  function api(action, payload) {
    var p = (payload && typeof payload === 'object') ? Object.assign({}, payload) : {};
    var mySid = sid();
    if (mySid && !p.session_id) p.session_id = mySid;
    var outerAction = String(action || '');
    if (p.action !== undefined && p.action !== null && String(p.action) !== outerAction && p.sub_action === undefined) {
      p.sub_action = p.action;
    }
    p.action = outerAction;
    var body;
    try { body = JSON.stringify(p); } catch (e) { return Promise.resolve({}); }
    if (!(window.ZivoEta && typeof window.ZivoEta.learningActionAsync === 'function')) return Promise.resolve({});
    return window.ZivoEta.learningActionAsync(p)
      .then(function (d) {
        if (!d || typeof d !== 'object') return {};
        if (d.state && typeof d.state === 'object') {
          var adopt = d.state;
          var fullKeys = ['mode', 'prefs', 'three_things', 'lessons', 'exit_ticket', 'spine', 'spec', 'parked'];
          var isFull = false;
          for (var fi = 0; fi < fullKeys.length; fi++) { if (adopt[fullKeys[fi]] !== undefined) { isFull = true; break; } }
          if (!isFull) adopt = Object.assign({}, state, adopt);
          setState(adopt);
          stateLoaded = true;
          notifyState();
          renderAll();
        } else if (d.prefs && typeof d.prefs === 'object') {
          prefs = d.prefs;
          if (state && typeof state === 'object') state.prefs = prefs;
          ZL.prefs = prefs;
          applyBodyModes(prefs);
        }
        return d;
      })
      .catch(function () { return {}; });
  }
  function invokeReplyHandlers(row, opts) {
    if (!row || !row.classList || !row.classList.contains('msg')) return;
    if (!row._zlHandlers) row._zlHandlers = [];
    var list = handlers.reply.slice();
    for (var i = 0; i < list.length; i++) {
      var fn = list[i];
      if (row._zlHandlers.indexOf(fn) >= 0) continue;
      row._zlHandlers.push(fn);
      try { fn(row, opts); } catch (e) {}
    }
  }
  function onReply(fn) {
    if (typeof fn !== 'function') return function () {};
    handlers.reply.push(fn);
    try { scanThread(false); } catch (e) {}
    try {
      var th = thread();
      var rows = th ? th.querySelectorAll('.msg.ai') : [];
      for (var i = 0; i < rows.length; i++) {
        var row = rows[i];
        if (row.dataset && row.dataset.zlMounted === '1') {
          invokeReplyHandlers(row, row._zlOpts || { history: true, messageId: rowMessageId(row) });
        }
      }
    } catch (e) {}
    return function () {
      var i = handlers.reply.indexOf(fn);
      if (i >= 0) handlers.reply.splice(i, 1);
      try {
        var th = thread();
        var rows2 = th ? th.querySelectorAll('.msg.ai') : [];
        for (var j = 0; j < rows2.length; j++) {
          if (rows2[j]._zlHandlers && rows2[j]._zlHandlers.indexOf(fn) >= 0) rows2[j]._zlHandlers.splice(rows2[j]._zlHandlers.indexOf(fn), 1);
        }
      } catch (e) {}
    };
  }
  function onState(fn) {
    if (typeof fn !== 'function') return function () {};
    handlers.state.push(fn);
    if (stateLoaded) { try { fn(state); } catch (e) {} }
    return function () {
      var i = handlers.state.indexOf(fn);
      if (i >= 0) handlers.state.splice(i, 1);
    };
  }
  function lessonFor(opts) {
    opts = opts || {};
    if (opts.lesson && typeof opts.lesson === 'object') return opts.lesson;
    var lessons = (state && state.lessons && typeof state.lessons === 'object') ? state.lessons : {};
    var mid = opts.messageId !== undefined && opts.messageId !== null ? opts.messageId : opts.message_id;
    if (mid !== undefined && mid !== null && lessons[String(mid)]) return lessons[String(mid)];
    if (opts.message_id && opts.lesson) return opts.lesson;
    return null;
  }
  function lessonForRow(row) {
    if (!row) return null;
    if (row._zlLesson && typeof row._zlLesson === 'object') return row._zlLesson;
    var mid = row.dataset ? row.dataset.messageId : '';
    if (mid) {
      var lessons = (state && state.lessons && typeof state.lessons === 'object') ? state.lessons : {};
      if (lessons[String(mid)]) return lessons[String(mid)];
    }
    return null;
  }
  function rowText(row) {
    if (!row) return '';
    try {
      var t = row._replyText;
      if (!t) {
        var tx = row.querySelector('.ai-text');
        t = tx ? tx.textContent : '';
      }
      return String(t || '');
    } catch (e) { return ''; }
  }
  function rowMessageId(row) {
    return (row && row.dataset && row.dataset.messageId) ? row.dataset.messageId : '';
  }
  function ask(text, itemId) {
    var t = String(text == null ? '' : text).trim();
    if (!t) return;
    try {
      if (typeof window.askFollowUp === 'function') {
        window.askFollowUp(t, itemId ? { learningPathItemId: String(itemId) } : undefined);
        return;
      }
    } catch (e) {}
    try {
      var inp = composerInput();
      if (inp) {
        inp.value = t;
        inp.dispatchEvent(new Event('input', { bubbles: true }));
      }
      if (typeof window.submitFromInput === 'function') {
        window.submitFromInput(itemId ? { learningPathItemId: String(itemId) } : undefined);
        return;
      }
      var sb = document.getElementById('sendBtn');
      if (sb && !sb.disabled) sb.click();
    } catch (e) {}
  }
  function getAudio() {
    if (!audioEl) {
      try { audioEl = new Audio(); audioEl.preload = 'auto'; } catch (e) { audioEl = null; }
    }
    return audioEl;
  }
  function stopSpeak() {
    speakCounter += 1;
    try {
      if (currentSpeakResolve) {
        var r = currentSpeakResolve;
        currentSpeakResolve = null;
        r(false);
      }
    } catch (e) {}
    try {
      if (audioEl) { audioEl.onended = null; audioEl.onerror = null; audioEl.pause(); try { audioEl.removeAttribute('src'); } catch (e) {} try { audioEl.load(); } catch (e) {} }
    } catch (e) {}
    try { if (window.speechSynthesis && window.speechSynthesis.cancel) window.speechSynthesis.cancel(); } catch (e) {}
  }
  function speakFallback(text, opts, mySeq) {
    return new Promise(function (resolve) {
      try {
        if (!window.speechSynthesis || typeof window.SpeechSynthesisUtterance === 'undefined') { resolve(false); return; }
        window.speechSynthesis.cancel();
        var u = new window.SpeechSynthesisUtterance(text);
        u.lang = opts.lang ? String(opts.lang) : 'en-US';
        var sp = Number(opts.speed);
        u.rate = isNaN(sp) ? 1 : clamp(sp, 0.5, 1.6);
        u.onend = function () { resolve(mySeq === speakCounter); };
        u.onerror = function () { resolve(false); };
        window.speechSynthesis.speak(u);
      } catch (e) { resolve(false); }
    });
  }
  function speak(text, opts) {
    opts = (opts && typeof opts === 'object') ? opts : {};
    var t = plain(text);
    if (!t) return Promise.resolve(false);
    stopSpeak();
    var mySeq = speakCounter;
    var payload = { text: t };
    var sp = Number(opts.speed);
    if (!isNaN(sp) && sp > 0) payload.speed = clamp(sp, 0.5, 1.6);
    if (opts.voice) payload.voice = String(opts.voice);
    var lang = opts.lang || opts.language;
    if (lang) payload.language = String(lang);
    return new Promise(function (resolve) {
      var settled = false;
      function done(v) {
        if (settled) return;
        settled = true;
        if (currentSpeakResolve === done) currentSpeakResolve = null;
        resolve(!!v);
      }
      currentSpeakResolve = done;
      window.ZivoEta.ttsAsync(payload)
        .then(function (res) { return (res && res.data) || {}; })
        .then(function (d) {
          if (mySeq !== speakCounter) return false;
          var b64 = d && (d.audio_b64 || d.audio);
          if (!b64) return speakFallback(t, opts, mySeq);
          var a = getAudio();
          if (!a) return speakFallback(t, opts, mySeq);
          return new Promise(function (res) {
            try {
              a.onended = function () { res(mySeq === speakCounter); };
              a.onerror = function () {
                if (mySeq === speakCounter) speakFallback(t, opts, mySeq).then(res); else res(false);
              };
              a.src = 'data:audio/wav;base64,' + b64;
              a.currentTime = 0;
              try {
                var clientRate = d && d.client ? clamp(isNaN(sp) || sp <= 0 ? 1 : sp, 0.5, 1.6) : 1;
                a.preservesPitch = true; a.webkitPreservesPitch = true;
                a.defaultPlaybackRate = clientRate; a.playbackRate = clientRate;
              } catch (e) {}
              a.volume = (prefs && prefs.whisper_mode) ? 0.65 : 1;
              var p;
              try { p = a.play(); } catch (e) { p = Promise.reject(e); }
              Promise.resolve(p).catch(function () {
                if (mySeq === speakCounter) speakFallback(t, opts, mySeq).then(res); else res(false);
              });
            } catch (e) { speakFallback(t, opts, mySeq).then(res); }
          });
        })
        .then(function (v) { done(v); })
        .catch(function () {
          if (mySeq !== speakCounter) { done(false); return; }
          speakFallback(t, opts, mySeq).then(done);
        });
    });
  }
  function recordSpeech(opts) {
    opts = (opts && typeof opts === 'object') ? opts : {};
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    var handle = { text: '', supported: typeof SR === 'function', stop: function () {}, start: function () {} };
    if (!SR) {
      try { if (typeof opts.onManual === 'function') opts.onManual(handle); } catch (e) {}
      try { if (typeof opts.onFallback === 'function') opts.onFallback(handle); } catch (e) {}
      try { if (typeof opts.onUnsupported === 'function') opts.onUnsupported(); } catch (e) {}
      return handle;
    }
    var rec, finalText = '', stopped = false, doneFired = false;
    try {
      rec = new SR();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = opts.lang || 'en-US';
    } catch (e) { handle.supported = false; return handle; }
    function emit() {
      handle.text = finalText;
      try { if (typeof opts.onText === 'function') opts.onText(finalText); } catch (e) {}
      try { if (typeof opts.onResult === 'function') opts.onResult(finalText); } catch (e) {}
      try { if (typeof opts.onFinal === 'function' && finalText) opts.onFinal(finalText); } catch (e) {}
    }
    function emitDone(t) {
      if (doneFired) return;
      doneFired = true;
      try { if (typeof opts.onDone === 'function') opts.onDone(t); } catch (e) {}
      try { if (typeof opts.onEnd === 'function') opts.onEnd(t); } catch (e) {}
      try { if (typeof opts.onStop === 'function') opts.onStop(t); } catch (e) {}
    }
    rec.onresult = function (ev) {
      try {
        var interim = '';
        var res = ev && ev.results ? ev.results : [];
        for (var i = ev.resultIndex || 0; i < res.length; i++) {
          var r = res[i];
          var txt = (r && r[0] && r[0].transcript) ? String(r[0].transcript) : '';
          if (r && r.isFinal) finalText += (finalText ? ' ' : '') + txt.trim();
          else interim += txt;
        }
        var combined = (finalText + (interim ? ' ' + interim : '')).trim();
        handle.text = finalText;
        try { if (typeof opts.onInterim === 'function') opts.onInterim(combined); } catch (e) {}
        try { if (typeof opts.onPartial === 'function') opts.onPartial(combined); } catch (e) {}
        try { if (typeof opts.onTranscript === 'function') opts.onTranscript(finalText); } catch (e) {}
        emit();
      } catch (e) {}
    };
    rec.onerror = function (ev) {
      try { if (typeof opts.onError === 'function') opts.onError(ev && ev.error ? ev.error : 'error'); } catch (e) {}
    };
    rec.onend = function () {
      emitDone(finalText);
    };
    handle.start = function () {
      stopped = false;
      doneFired = false;
      try { rec.start(); return true; } catch (e) { return false; }
    };
    handle.stop = function () {
      stopped = true;
      try { rec.stop(); } catch (e) {}
      emitDone(finalText);
    };
    try { rec.start(); } catch (e) { handle.supported = false; }
    return handle;
  }

  /* -- Modal / popover shell ------------------------------------------ */
  function trapTab(ev, card) {
    try {
      var nodes = card.querySelectorAll('a[href],button:not([disabled]),textarea:not([disabled]),input:not([disabled]),select:not([disabled]),[tabindex]:not([tabindex="-1"])');
      var list = [];
      for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if (n.hidden) continue;
        if (n.offsetParent === null && n !== document.activeElement) continue;
        list.push(n);
      }
      if (!list.length) { ev.preventDefault(); card.focus(); return; }
      var first = list[0], last = list[list.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
      else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
    } catch (e) {}
  }
  function closeModal() {
    if (modalCtx) { var c = modalCtx; modalCtx = null; try { c.close(); } catch (e) {} }
  }
  function openModal(opts) {
    opts = (opts && typeof opts === 'object') ? opts : {};
    closeModal();
    var prevFocus = document.activeElement;
    var overlay = el('div', 'zl-modal-overlay');
    var card = el('div', 'zl-modal' + (opts.wide ? ' zl-modal-wide' : ''));
    var titleId = uid('mt');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-labelledby', titleId);
    card.tabIndex = -1;
    var head = el('div', 'zl-modal-head');
    var titles = el('div', 'zl-modal-titles');
    if (opts.kicker) titles.appendChild(el('div', 'zl-kicker', opts.kicker));
    var h = el('h2', 'zl-modal-title', opts.title || 'Learning');
    h.id = titleId;
    titles.appendChild(h);
    var closeBtn = btn('Close', 'zl-modal-close', function () { ctx.close(); }, { ariaLabel: 'Close dialog' });
    head.appendChild(titles);
    head.appendChild(closeBtn);
    var body = el('div', 'zl-modal-body');
    if (opts.body && opts.body.nodeType) body.appendChild(opts.body);
    else if (typeof opts.body === 'string') body.textContent = opts.body;
    card.appendChild(head);
    card.appendChild(body);
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    var ctx = {
      overlay: overlay, card: card, body: body, titleEl: h, titlesEl: titles,
      prevFocus: prevFocus, onClose: opts.onClose, close: closeCtx
    };
    function onKey(ev) {
      if (ev.key === 'Escape') {
        if (popoverEl) return;
        ev.preventDefault();
        ev.stopPropagation();
        closeCtx();
      } else if (ev.key === 'Tab') {
        trapTab(ev, card);
      }
    }
    ctx.onKey = onKey;
    overlay.addEventListener('mousedown', function (ev) { if (ev.target === overlay) closeCtx(); });
    document.addEventListener('keydown', onKey, true);
    modalCtx = ctx;
    setTimeout(function () {
      try {
        var f = card.querySelector('.zl-modal-body textarea,.zl-modal-body input,.zl-modal-body select,.zl-modal-body button:not([disabled]),button:not(.zl-modal-close)');
        if (f) f.focus({ preventScroll: true }); else card.focus({ preventScroll: true });
      } catch (e) {}
    }, 0);
    function closeCtx() {
      try { document.removeEventListener('keydown', ctx.onKey, true); } catch (e) {}
      try { if (overlay.parentNode) overlay.parentNode.removeChild(overlay); } catch (e) {}
      if (modalCtx === ctx) modalCtx = null;
      try {
        if (typeof ctx.onClose === 'function') ctx.onClose();
        else if (typeof opts.onClose === 'function') opts.onClose();
      } catch (e) {}
      try { if (prevFocus && typeof prevFocus.focus === 'function') prevFocus.focus({ preventScroll: true }); } catch (e) {}
    }
    return ctx;
  }
  function closePopover() {
    if (popoverEl && popoverEl.parentNode) popoverEl.parentNode.removeChild(popoverEl);
    popoverEl = null;
    try { if (popoverAnchor && popoverAnchor.setAttribute) popoverAnchor.setAttribute('aria-expanded', 'false'); } catch (e) {}
    popoverAnchor = null;
  }
  function positionPopover(pop, anchor) {
    try {
      var r = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : { left: 12, bottom: 60, top: 40 };
      var pr = pop.getBoundingClientRect();
      var vw = window.innerWidth || 390, vh = window.innerHeight || 700;
      var w = pr.width || 260, h = pr.height || 200;
      var left = clamp(r.left, 8, Math.max(8, vw - w - 8));
      var top = r.bottom + 6;
      if (top + h > vh - 8) top = Math.max(8, r.top - h - 6);
      pop.style.left = left + 'px';
      pop.style.top = top + 'px';
    } catch (e) {}
  }
  function openPopover(anchor, build, opts) {
    closePopover();
    opts = (opts && typeof opts === 'object') ? opts : {};
    var pop = el('div', 'zl-pop' + (opts.cls ? ' ' + opts.cls : ''));
    pop.setAttribute('role', opts.role || 'dialog');
    if (opts.label) pop.setAttribute('aria-label', opts.label);
    pop.tabIndex = -1;
    try { build(pop, closePopover); } catch (e) {}
    document.body.appendChild(pop);
    popoverEl = pop;
    popoverAnchor = anchor || null;
    try {
      if (anchor && anchor.setAttribute && (anchor.getAttribute('aria-haspopup') || anchor.classList.contains('zl-more-btn'))) anchor.setAttribute('aria-expanded', 'true');
    } catch (e) {}
    positionPopover(pop, anchor);
    setTimeout(function () {
      try {
        if (popoverEl !== pop) return;
        var f = pop.querySelector('button:not([disabled]),textarea,input,select,a[href]');
        if (f) f.focus({ preventScroll: true }); else pop.focus({ preventScroll: true });
      } catch (e) {}
    }, 0);
    return pop;
  }
  function menuItem(label, onClick, cls) {
    var b = btn(label, 'zl-menu-item' + (cls ? ' ' + cls : ''), function (ev) { closePopover(); try { onClick(ev); } catch (e) {} });
    b.setAttribute('role', 'menuitem');
    return b;
  }
  function openModeMenu(anchor, currentMode) {
    openPopover(anchor, function (pop) {
      pop.classList.add('zl-menu');
      pop.setAttribute('role', 'menu');
      pop.setAttribute('aria-label', 'Learning mode');
      MODES.forEach(function (m) {
        var b = menuItem(MODE_LABELS[m] + (m === currentMode ? ' (active)' : ''), function () { setMode(m); }, m === currentMode ? 'is-active' : '');
        b.setAttribute('role', 'menuitemradio');
        b.setAttribute('aria-checked', m === currentMode ? 'true' : 'false');
        pop.appendChild(b);
      });
    }, { label: 'Learning mode', cls: 'zl-menu' });
  }
  function openConfirmNote(opts) {
    opts = (opts && typeof opts === 'object') ? opts : {};
    var wrap = el('div', 'zl-form');
    if (opts.text) wrap.appendChild(el('p', 'zl-card-text', opts.text));
    var quote = '';
    if (opts.quote) {
      var qBox = el('div', 'zl-quote', opts.quote);
      wrap.appendChild(qBox);
      quote = opts.quote;
    }
    if (opts.withWhy === false) {
      var noteWrap = el('label', 'zl-field');
      noteWrap.appendChild(el('span', 'zl-label', opts.noteLabel || 'Note'));
      var note = el('textarea', 'zl-textarea');
      note.rows = 3;
      note.value = opts.note || '';
      noteWrap.appendChild(note);
      wrap.appendChild(noteWrap);
    } else if (opts.withWhy) {
      var wWrap = el('label', 'zl-field');
      wWrap.appendChild(el('span', 'zl-label', 'Why park it? (optional)'));
      var why = el('input', 'zl-input');
      why.type = 'text';
      why.placeholder = 'e.g. ask after the exam';
      wWrap.appendChild(why);
      wrap.appendChild(wWrap);
      wrap._why = why;
    }
    if (opts.fields && opts.fields.length) {
      opts.fields.forEach(function (f) {
        var lw = el('label', 'zl-field');
        lw.appendChild(el('span', 'zl-label', f.label || ''));
        var inp = el(f.multiline ? 'textarea' : 'input', f.multiline ? 'zl-textarea' : 'zl-input');
        if (!f.multiline) inp.type = 'text';
        if (f.multiline) inp.rows = f.rows || 3;
        inp.value = f.value || '';
        if (f.placeholder) inp.placeholder = f.placeholder;
        lw.appendChild(inp);
        wrap.appendChild(lw);
        f._input = inp;
      });
    }
    var actions = el('div', 'zl-actions-row');
    var onOk = opts.onOk;
    var okBtn = btn(opts.okLabel || 'Save', 'zl-btn is-primary', function () {
      var payload = { quote: quote };
      if (opts.withWhy) payload.why = (wrap._why && wrap._why.value || '').trim();
      if (opts.withWhy === false) payload.note = (wrap.querySelector('textarea') || {}).value || '';
      if (opts.fields) {
        payload.values = opts.fields.map(function (f) { return f._input ? f._input.value.trim() : ''; });
      }
      ctx.close();
      if (typeof onOk === 'function') { try { onOk(payload); } catch (e) {} }
    });
    var cancel = btn(opts.cancelLabel || 'Cancel', 'zl-btn', function () { ctx.close(); });
    actions.appendChild(okBtn);
    actions.appendChild(cancel);
    wrap.appendChild(actions);
    var ctx = openModal({ title: opts.title || 'Note', kicker: opts.kicker || '', body: wrap });
    wrap._inputs = opts.fields;
    return ctx;
  }
  function setBusy(b, busy, busyLabel, normalLabel) {
    if (!b) return;
    b.disabled = !!busy;
    b.textContent = busy ? (busyLabel || 'Working...') : (normalLabel || b.dataset.zlLabel || '');
    if (!busyLabel && !normalLabel) b.textContent = busy ? 'Working...' : (b.dataset.zlLabel || '');
  }
  function markBusy(b, busy, busyLabel) {
    if (!b) return;
    if (!b.dataset.zlLabel) b.dataset.zlLabel = b.textContent;
    b.disabled = !!busy;
    b.textContent = busy ? (busyLabel || 'Working...') : b.dataset.zlLabel;
  }

  /* -- UI mount: composer pill, study tools --------------------------- */
  function svgIcon(cls, paths, strokeW) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', cls);
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', String(strokeW || 1.75));
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    for (var i = 0; i < paths.length; i++) {
      var spec = paths[i];
      var node = document.createElementNS('http://www.w3.org/2000/svg', spec.tag || 'path');
      var keys = Object.keys(spec);
      for (var k = 0; k < keys.length; k++) {
        if (keys[k] !== 'tag') node.setAttribute(keys[k], spec[keys[k]]);
      }
      svg.appendChild(node);
    }
    return svg;
  }
  function ensureComposerButtons() {
    var comp = composerEl();
    if (!comp) return;
    var input = composerInput();
    var tools = document.getElementById('zl-tools-btn');
    if (!tools) {
      tools = btn('', 'zl-tools-btn', function (ev) {
        ev.stopPropagation();
        openToolsMenu(tools);
      }, { ariaLabel: 'Study tools', title: 'Study tools', id: 'zl-tools-btn' });
      tools.setAttribute('aria-haspopup', 'menu');
      tools.setAttribute('aria-expanded', 'false');
      tools.appendChild(svgIcon('zl-comp-ico', [
        { tag: 'rect', x: '4', y: '4', width: '6.5', height: '6.5', rx: '1.6' },
        { tag: 'rect', x: '13.5', y: '4', width: '6.5', height: '6.5', rx: '1.6' },
        { tag: 'rect', x: '4', y: '13.5', width: '6.5', height: '6.5', rx: '1.6' },
        { tag: 'rect', x: '13.5', y: '13.5', width: '6.5', height: '6.5', rx: '1.6' }
      ], 1.75));
      tools.appendChild(el('span', 'zl-comp-label', 'Tools'));
      if (input && input.parentNode === comp) comp.insertBefore(tools, input); else comp.appendChild(tools);
    }
    var pill = document.getElementById('zl-composer-mode');
    if (!pill) {
      pill = btn('', 'zl-mode-pill', function (ev) {
        ev.stopPropagation();
        currentModeLabelEl = pill;
        openModeMenu(pill, currentMode());
        pill.setAttribute('aria-expanded', 'true');
      }, { ariaLabel: 'Learning mode', id: 'zl-composer-mode' });
      pill.setAttribute('aria-haspopup', 'menu');
      pill.setAttribute('aria-expanded', 'false');
      pill.appendChild(el('span', 'zl-comp-label', 'Explain'));
      pill.appendChild(svgIcon('zl-comp-caret', [{ d: 'M6.5 9.5 12 15l5.5-5.5' }], 2.1));
      if (input && input.parentNode === comp) comp.insertBefore(pill, input); else comp.appendChild(pill);
    }
    /* The composer plus menu owns Tools, learning mode and Check code now.
       Keep the legacy buttons mounted but hidden for existing API/test hooks. */
    tools.hidden = true;
    pill.hidden = true;
    try { decorateUploadButton(); } catch (e) {}
    updateComposerPill();
  }
  var currentModeLabelEl = null;
  function currentMode() {
    var m = state && typeof state.mode === 'string' ? state.mode : 'explain';
    return MODES.indexOf(m) >= 0 ? m : 'explain';
  }
  function updateComposerPill() {
    var pill = document.getElementById('zl-composer-mode');
    if (!pill) return;
    var m = currentMode();
    var lbl = pill.querySelector('.zl-comp-label');
    if (!lbl) {
      pill.textContent = '';
      lbl = el('span', 'zl-comp-label', '');
      pill.appendChild(lbl);
      pill.appendChild(svgIcon('zl-comp-caret', [{ d: 'M6.5 9.5 12 15l5.5-5.5' }], 2.1));
    }
    lbl.textContent = MODE_SHORT[m] || MODE_LABELS[m];
    pill.setAttribute('aria-label', 'Learning mode: ' + MODE_LABELS[m] + '. Change mode');
    pill.classList.toggle('is-coach', m === 'coach');
    pill.classList.toggle('is-active-mode', m !== 'explain');
  }
  function titleCase(s) {
    return String(s || '').replace(/[_-]+/g, ' ').replace(/\b[a-z]/g, function (c) { return c.toUpperCase(); });
  }
  function autopilotText() {
    var ap = (prefs && prefs.autopilot && typeof prefs.autopilot === 'object') ? prefs.autopilot : {};
    var style = state.active_style || ap.style || ap.active_style || '';
    if (style && typeof style === 'object') style = style.style || style.name || '';
    if (!style && ap.enabled === false) return '';
    if (!style) return '';
    var subj = (typeof state.active_style === 'object' && state.active_style ? (state.active_style.subject || '') : '') || ap.subject || (state.spec && state.spec.subject) || '';
    var label = titleCase(style);
    if (subj) label += ', picked for ' + subj;
    else label += ', picked for this chat';
    return label;
  }
  function specFromState() {
    if (state.spec && typeof state.spec === 'object') return state.spec;
    if (prefs && prefs.spec && typeof prefs.spec === 'object') return prefs.spec;
    return {};
  }
  function specText() {
    var s = specFromState();
    var parts = [];
    if (s.board) parts.push(safeText(s.board, 40));
    if (s.subject) parts.push(safeText(s.subject, 50));
    if (s.tier) parts.push(safeText(s.tier, 30));
    var dl = s.days_left;
    if (dl === undefined || dl === null) dl = s.daysLeft;
    if (dl !== undefined && dl !== null && dl !== '') parts.push(String(dl) + ' days');
    else if (s.date) parts.push(safeText(s.date, 20));
    return parts.join(' - ');
  }
  function spineStats() {
    var sp = state && state.spine && typeof state.spine === 'object' ? state.spine : null;
    var stats = sp && sp.stats && typeof sp.stats === 'object' ? sp.stats : null;
    if (!stats) return '';
    var total = toInt(stats.total, 0), mastered = toInt(stats.mastered, 0);
    if (!total) return '';
    return 'Map ' + mastered + '/' + total;
  }
  function renderStrip() {
    var strip = document.getElementById('zl-strip');
    if (!strip) return;
    strip.textContent = '';
    var inner = el('div', 'zl-strip-inner');
    var row = el('div', 'zl-strip-row');
    var mode = currentMode();
    var selWrap = el('label', 'zl-mode-wrap');
    selWrap.appendChild(el('span', 'zl-sr', 'Learning mode'));
    var sel = el('select', 'zl-select');
    sel.id = 'zl-mode-select';
    sel.setAttribute('aria-label', 'Learning mode');
    MODES.forEach(function (m) {
      var o = el('option', '', MODE_LABELS[m]);
      o.value = m;
      if (m === mode) o.selected = true;
      sel.appendChild(o);
    });
    sel.addEventListener('change', function () { setMode(sel.value); });
    selWrap.appendChild(sel);
    row.appendChild(selWrap);
    var contract = el('span', 'zl-contract', MODE_HINTS[mode] || '');
    contract.id = 'zl-contract-text';
    row.appendChild(contract);
    row.appendChild(el('span', 'zl-strip-spacer'));
    var apText = autopilotText();
    if (apText) {
      var ap = el('span', 'zl-chip zl-chip-soft', apText);
      ap.title = 'Style autopilot. It learns what works per subject.';
      ap.id = 'zl-autopilot-chip';
      row.appendChild(ap);
    } else {
      var apEmpty = el('span', 'zl-chip zl-chip-soft', '');
      apEmpty.id = 'zl-autopilot-chip';
      apEmpty.hidden = true;
      row.appendChild(apEmpty);
    }
    var st = specText();
    var specBtn = btn(st || 'Exam radar', 'zl-chip zl-chip-btn', function () {
      openSpecModal();
    }, { ariaLabel: st ? 'Exam radar: ' + st + '. Edit exam settings' : 'Set your exam board, subject and date' });
    specBtn.id = 'zl-spec-chip';
    if (!st) specBtn.classList.add('zl-chip-ghost');
    row.appendChild(specBtn);
    var mapLabel = spineStats() || 'Map';
    var mapBtn = btn(mapLabel, 'zl-chip zl-chip-btn', function () { openMindscape(); }, { ariaLabel: 'Open knowledge map' });
    mapBtn.id = 'zl-map-chip';
    row.appendChild(mapBtn);
    var wrapBtn = btn('Bookmark', 'zl-chip zl-chip-btn', function () { openWrapUp(); }, { ariaLabel: 'Leave a bookmark for where we landed', id: 'zl-wrap-btn' });
    row.appendChild(wrapBtn);
    row.appendChild(btn('Exit', 'zl-chip zl-chip-btn', function () {
      if (currentMode() === 'explain') { toast('Already in Explain mode'); return; }
      setMode('explain');
    }, { title: 'Exit this mode and return to Explain' }));
    var more = btn('More', 'zl-chip zl-chip-btn', function (ev) {
      ev.stopPropagation();
      openStripMenu(more);
    }, { ariaLabel: 'More learning tools' });
    more.id = 'zl-strip-more';
    more.setAttribute('aria-haspopup', 'menu');
    more.setAttribute('aria-expanded', 'false');
    row.appendChild(more);
    inner.appendChild(row);
    strip.appendChild(inner);
    strip.hidden = !isTutorPage();
  }
  function openStripMenu(anchor) {
    openPopover(anchor, function (pop) {
      pop.classList.add('zl-menu');
      pop.setAttribute('role', 'menu');
      pop.setAttribute('aria-label', 'Learning tools');
      pop.appendChild(menuItem('Mindscape map', function () { openMindscape(); }));
      pop.appendChild(menuItem('Proofs and passport', function () { openProofs(); }));
      pop.appendChild(menuItem('Course Forge', function () { openCourseForge(); }));
      pop.appendChild(menuItem('Question Swap', function () { openSwapModal(''); }));
      pop.appendChild(menuItem('Monday Call', function () { openMondayModal(); }));
      pop.appendChild(menuItem('Start Monday Call now', function () { openMondayCall(); }));
      pop.appendChild(menuItem('Class Mode', function () { openClassModal(); }));
      pop.appendChild(menuItem('Topic Watch', function () { openWatchModal(); }));
      pop.appendChild(menuItem('Margin notes', function () { openMarginsModal(); }));
      pop.appendChild(menuItem('Look how far', function () { openLookback(''); }));
      pop.appendChild(menuItem('Learning settings', function () { openSettingsModal(); }));
    }, { label: 'Learning tools', cls: 'zl-menu' });
  }
  function setMode(m, opts) {
    if (MODES.indexOf(m) < 0) m = 'lesson';
    state.mode = m;
    renderStrip();
    updateComposerPill();
    return api('set_mode', { mode: m }).then(function (d) {
      if (!d || d.ok === false) { return d; }
      if (d.state) renderAll();
      else {
        if (d.mode && MODES.indexOf(d.mode) >= 0) state.mode = d.mode;
        renderStrip(); updateComposerPill();
        refreshState();
      }
      if (!opts || !opts.silent) toast('Mode: ' + MODE_LABELS[m]);
      return d;
    });
  }

  /* -- Composer plus menu (ChatGPT-style sheet) ----------------------- */
  var PLUS_ICONS = {
    paperclip: [{ d: 'M21.4 11.6 12.9 20a4.6 4.6 0 0 1-6.5-6.5l8.5-8.5a3.1 3.1 0 0 1 4.4 4.4l-8.5 8.5a1.6 1.6 0 0 1-2.2-2.2l7.7-7.7' }],
    tools: [
      { tag: 'rect', x: '4', y: '4', width: '6.5', height: '6.5', rx: '1.6' },
      { tag: 'rect', x: '13.5', y: '4', width: '6.5', height: '6.5', rx: '1.6' },
      { tag: 'rect', x: '4', y: '13.5', width: '6.5', height: '6.5', rx: '1.6' },
      { tag: 'rect', x: '13.5', y: '13.5', width: '6.5', height: '6.5', rx: '1.6' }
    ],
    explain: [
      { d: 'M12 3.2l1.7 4.7 4.7 1.7-4.7 1.7L12 16l-1.7-4.7L5.6 9.6l4.7-1.7L12 3.2Z' },
      { d: 'M18.4 15.2l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7.7-2Z' }
    ],
    code: [{ d: 'M8.5 8 4.5 12l4 4M15.5 8l4 4-4 4M13.2 6l-2.4 12' }],
    gallery: [
      { tag: 'circle', cx: '12', cy: '12', r: '8.6' },
      { d: 'M15.6 8.4l-2 5.2-5.2 2 2-5.2 5.2-2Z' }
    ],
    snap: [
      { d: 'M4 8.5A2.5 2.5 0 0 1 6.5 6h1.2l.9-1.4A1.5 1.5 0 0 1 9.9 4h4.2a1.5 1.5 0 0 1 1.3.6L16.3 6h1.2A2.5 2.5 0 0 1 20 8.5v8A2.5 2.5 0 0 1 17.5 19h-11A2.5 2.5 0 0 1 4 16.5v-8Z' },
      { tag: 'circle', cx: '12', cy: '12.5', r: '3.1' }
    ],
    figure: [{ d: 'M4 19h16M7 16l3-5 3 3 4-7' }],
    page: [{ d: 'M7 3h7l4 4v14H7zM14 3v4h4M9.5 12h5M9.5 15.5h5' }],
    ink: [{ d: 'M4 20l4-1 10.5-10.5a2.1 2.1 0 0 0-3-3L5 16l-1 4ZM13.5 7.5l3 3' }],
    label: [{ d: 'M4 4h7l9 9-7 7-9-9V4ZM8.2 8.2h.01' }],
    pastPaper: [{ d: 'M9 4h6v3H9zM8 5H6v15h12V5h-2M9 11h6M9 15h4' }],
    syllabus: [{ d: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01' }],
    lecture: [{ d: 'M4 14v-2a8 8 0 0 1 16 0v2M4 14a2 2 0 0 1 2-2h1v6H6a2 2 0 0 1-2-2v-2ZM20 14a2 2 0 0 0-2-2h-1v6h1a2 2 0 0 0 2-2v-2Z' }],
    whiteboard: [{ d: 'M4 5h16v11H4zM8 20l4-4 4 4' }],
    back: [{ d: 'M19 12H5M11 6l-6 6 6 6' }],
    check: [{ d: 'M5 12.5l4.2 4.2L19 7' }],
    cards: [{ tag: 'rect', x: '4.5', y: '6', width: '12.5', height: '13', rx: '2.2' }, { d: 'M8 10h5M8 13.5h3' }],
    chevron: [{ d: 'M9.5 6.5 15 12l-5.5 5.5' }]
  };
  var PLUS_TOOL_COPY = {
    snap: ['Snap to teach', 'Photo of a problem, then step-by-step coaching'],
    figure: ['Figure lens', 'Read a graph, chart or figure'],
    page: ['Page to lesson', 'Turn a textbook page into a mini-lesson'],
    ink: ['Ink to outline', 'Sketch your working and get an outline'],
    label: ['Label this diagram', 'Quiz the parts of a diagram'],
    past_paper: ['Past paper to mock exam', 'Extract questions and run a timed mock'],
    syllabus: ['Syllabus to study set', 'Turn a course outline into topics'],
    lecture: ['Lecture reel', 'Turn a long explanation into highlights'],
    whiteboard: ['Whiteboard', 'Sketch working and find the weak step']
  };
  var PLUS_TOOL_ICONS = {
    snap: 'snap', figure: 'figure', page: 'page', ink: 'ink', label: 'label',
    past_paper: 'pastPaper', syllabus: 'syllabus', lecture: 'lecture', whiteboard: 'whiteboard'
  };
  function decorateUploadButton() {
    var b = document.querySelector('.composer > .zivo-upload-btn');
    if (!b) return null;
    if (b.getAttribute('data-zl-plus') !== '1') {
      b.setAttribute('data-zl-plus', '1');
      b.setAttribute('aria-haspopup', 'menu');
      b.setAttribute('aria-expanded', 'false');
      b.setAttribute('aria-label', 'Add photos and files, and study tools');
      b.title = 'Add photos and files, and study tools';
    }
    return b;
  }
  function plusRow(opts) {
    var b = el('button', 'zl-plus-row' + (opts.cls ? ' ' + opts.cls : ''));
    b.type = 'button';
    b.setAttribute('role', opts.role || 'menuitem');
    if (opts.checked !== undefined) b.setAttribute('aria-checked', opts.checked ? 'true' : 'false');
    if (opts.icon) b.appendChild(svgIcon('zl-plus-ico', PLUS_ICONS[opts.icon] || PLUS_ICONS.tools, 1.8));
    var text = el('span', 'zl-plus-text');
    text.appendChild(el('span', 'zl-plus-label', opts.label));
    if (opts.desc) text.appendChild(el('span', 'zl-plus-desc', opts.desc));
    b.appendChild(text);
    if (opts.checked) b.appendChild(svgIcon('zl-plus-check', PLUS_ICONS.check, 2.2));
    else if (opts.chevron) b.appendChild(svgIcon('zl-plus-chev', PLUS_ICONS.chevron, 2.1));
    b.addEventListener('click', function (ev) {
      ev.stopPropagation();
      try { opts.onClick(ev, b); } catch (e) {}
    });
    return b;
  }
  function plusMoreRow(label, onClick) {
    var b = btn(label, 'zl-plus-more-item', function (ev) {
      ev.stopPropagation();
      closePopover();
      try { onClick(ev); } catch (e) {}
    });
    b.setAttribute('role', 'menuitem');
    return b;
  }
  function plusGroupLabel(text) {
    var d = el('div', 'zl-plus-group', text);
    d.setAttribute('role', 'presentation');
    return d;
  }
  function plusHead(pop, title, onBack) {
    var head = el('div', 'zl-plus-head');
    head.setAttribute('role', 'presentation');
    if (onBack) {
      var back = btn('', 'zl-plus-back', function (ev) {
        ev.stopPropagation();
        onBack();
      }, { ariaLabel: 'Back', title: 'Back' });
      back.appendChild(svgIcon('zl-plus-back-ico', PLUS_ICONS.back, 2));
      back.appendChild(el('span', '', 'Back'));
      head.appendChild(back);
    }
    head.appendChild(el('span', 'zl-plus-head-title', title));
    pop.appendChild(head);
  }
  function focusPlusItem(pop) {
    setTimeout(function () {
      try {
        if (popoverEl !== pop) return;
        var f = pop.querySelector('.zl-plus-row, .zl-plus-more-item') || pop.querySelector('.zl-plus-back');
        if (f) f.focus({ preventScroll: true });
      } catch (e) {}
    }, 0);
  }
  function openUploadPicker() {
    try {
      if (window.ZivoUpload && typeof window.ZivoUpload.openFilePicker === 'function') {
        window.ZivoUpload.openFilePicker();
        return;
      }
      var input = document.querySelector('.composer .zivo-upload-input');
      if (input) input.click();
    } catch (e) {}
  }
  function openCheckCode() {
    try {
      if (window.ZivoVerify && typeof window.ZivoVerify.ask === 'function') {
        window.ZivoVerify.ask('Check code');
        return;
      }
    } catch (e) {}
    var vb = document.getElementById('zl-verify-btn');
    if (vb) { try { vb.click(); return; } catch (e) {} }
    try { ask('Check code'); } catch (e) {}
  }
  function openAllToolsGallery() {
    try {
      if (window.ZivoNav && typeof window.ZivoNav.open === 'function') {
        window.ZivoNav.open();
        return;
      }
    } catch (e) {}
    try { if (typeof window.navigatePage === 'function') window.navigatePage('tools'); } catch (e) {}
  }
  function renderPlusMain(pop) {
    pop.textContent = '';
    pop.setAttribute('aria-label', 'Add files and tools');
    pop.appendChild(plusRow({
      icon: 'paperclip', label: 'Add photos & files', desc: 'Upload from computer',
      onClick: function () { closePopover(); openUploadPicker(); }
    }));
    pop.appendChild(plusRow({
      icon: 'check', label: 'Quick check', desc: 'One question from the latest answer',
      onClick: function () {
        closePopover();
        try { if (window.ZivoStudyChat && window.ZivoStudyChat.quickCheckFromLatest) window.ZivoStudyChat.quickCheckFromLatest(); } catch (e) {}
      }
    }));
    pop.appendChild(plusRow({
      icon: 'cards', label: 'Flashcards', desc: 'A few cards from the latest answer',
      onClick: function () {
        closePopover();
        try { if (window.ZivoStudyChat && window.ZivoStudyChat.flashcardsFromLatest) window.ZivoStudyChat.flashcardsFromLatest(); } catch (e) {}
      }
    }));
    pop.appendChild(plusRow({
      icon: 'figure', label: 'Diagram', desc: 'Open the Diagrams tool',
      onClick: function () {
        closePopover();
        try { if (window.ZivoStudyChat && window.ZivoStudyChat.openTool) window.ZivoStudyChat.openTool('diagrams'); else navigatePage('diagrams'); } catch (e) {}
      }
    }));
    pop.appendChild(plusRow({
      icon: 'page', label: 'Study notes', desc: 'Open the Notes tool',
      onClick: function () {
        closePopover();
        try { if (window.ZivoStudyChat && window.ZivoStudyChat.openTool) window.ZivoStudyChat.openTool('notes'); else navigatePage('notes'); } catch (e) {}
      }
    }));
    pop.appendChild(plusRow({
      icon: 'tools', label: 'More tools', desc: 'Other study actions',
      chevron: true, onClick: function () { renderPlusTools(pop); }
    }));
    pop.appendChild(plusRow({
      icon: 'gallery', label: 'Tools', desc: 'All Zivo tools in their own space',
      onClick: function () { closePopover(); openAllToolsGallery(); }
    }));
    try { if (popoverEl === pop && popoverAnchor) positionPopover(pop, popoverAnchor); } catch (e) {}
  }
  function renderPlusTools(pop) {
    pop.textContent = '';
    pop.setAttribute('aria-label', 'Study tools');
    plusHead(pop, 'Study tools', function () { renderPlusMain(pop); focusPlusItem(pop); });
    STUDY_TOOLS.forEach(function (tool) {
      var copy = PLUS_TOOL_COPY[tool.kind] || [tool.label, ''];
      pop.appendChild(plusRow({
        icon: PLUS_TOOL_ICONS[tool.kind] || 'tools',
        label: copy[0], desc: copy[1],
        onClick: function () { closePopover(); runStudyTool(tool); }
      }));
    });
    pop.appendChild(plusGroupLabel('More tools'));
    function more(label, fn) { pop.appendChild(plusMoreRow(label, fn)); }
    if (window.ZivoVerify && typeof window.ZivoVerify.startCodeSense === 'function') {
      more('Code Sense (5 min)', function () { window.ZivoVerify.startCodeSense(); });
    }
    more('Bookmark', function () { openWrapUp(); });
    more('Exam radar', function () { openSpecModal(); });
    more('Mindscape map', function () { openMindscape(); });
    more('Proofs and passport', function () { openProofs(); });
    more('Course Forge', function () { openCourseForge(); });
    more('Question Swap', function () { openSwapModal(''); });
    more('Monday Call', function () { openMondayModal(); });
    more('Start Monday Call now', function () { openMondayCall(); });
    more('Class Mode', function () { openClassModal(); });
    more('Topic Watch', function () { openWatchModal(); });
    more('Margin notes', function () { openMarginsModal(); });
    more('Look how far', function () { openLookback(''); });
    more('Learning settings', function () { openSettingsModal(); });
    try {
      var zv = window.ZivoVoice;
      if (zv && typeof zv.toggleWhisper === 'function') {
        pop.appendChild(plusGroupLabel('Voice tools'));
        more('Whisper Class', function () { zv.toggleWhisper(); });
        if (typeof zv.openShadowCoach === 'function') more('Shadow Coach', function () { zv.openShadowCoach(); });
        if (typeof zv.openWalkRecall === 'function') more('Walk and Recall', function () { zv.openWalkRecall(); });
        if (typeof zv.openRecap === 'function') more('Two-Host Recap', function () { zv.openRecap(); });
        if (typeof zv.openSayExam === 'function') more('Say-It Exam', function () { zv.openSayExam(); });
        if (typeof zv.openJot === 'function') more('Jot a thought', function () { zv.openJot(); });
      }
    } catch (e) {}
    try { if (popoverEl === pop && popoverAnchor) positionPopover(pop, popoverAnchor); } catch (e) {}
    focusPlusItem(pop);
  }
  function renderPlusModes(pop) {
    pop.textContent = '';
    pop.setAttribute('aria-label', 'Learning mode');
    plusHead(pop, 'Learning mode', function () { renderPlusMain(pop); focusPlusItem(pop); });
    var cur = currentMode();
    MODES.forEach(function (m) {
      pop.appendChild(plusRow({
        icon: 'explain', role: 'menuitemradio', checked: m === cur,
        label: MODE_LABELS[m],
        desc: MODE_HINTS[m] || '',
        onClick: function () { closePopover(); setMode(m); }
      }));
    });
    try { if (popoverEl === pop && popoverAnchor) positionPopover(pop, popoverAnchor); } catch (e) {}
    focusPlusItem(pop);
  }
  function togglePlusMenu(anchor) {
    if (popoverEl && popoverAnchor === anchor && popoverEl.classList.contains('zl-plus-menu')) {
      closePopover();
      return;
    }
    openPopover(anchor, function (pop) {
      renderPlusMain(pop);
    }, { label: 'Add files and tools', role: 'menu', cls: 'zl-plus-menu' });
  }

  /* -- Study tools menu ----------------------------------------------- */
  function openToolsMenu(anchor) {
    openPopover(anchor, function (pop) {
      pop.classList.add('zl-menu');
      pop.setAttribute('role', 'menu');
      pop.setAttribute('aria-label', 'Study tools');
      STUDY_TOOLS.forEach(function (tool) {
        pop.appendChild(menuItem(tool.label, function () { runStudyTool(tool); }));
      });
      pop.appendChild(el('div', 'zl-menu-sep'));
      if (window.ZivoVerify && typeof window.ZivoVerify.startCodeSense === 'function') {
        pop.appendChild(menuItem('Code Sense (5 min)', function () { window.ZivoVerify.startCodeSense(); }));
      }
      pop.appendChild(menuItem('Bookmark', function () { openWrapUp(); }));
      pop.appendChild(menuItem('Exam radar', function () { openSpecModal(); }));
      pop.appendChild(menuItem('Mindscape map', function () { openMindscape(); }));
      pop.appendChild(menuItem('Proofs and passport', function () { openProofs(); }));
      pop.appendChild(menuItem('Course Forge', function () { openCourseForge(); }));
      pop.appendChild(menuItem('Question Swap', function () { openSwapModal(''); }));
      pop.appendChild(menuItem('Monday Call', function () { openMondayModal(); }));
      pop.appendChild(menuItem('Start Monday Call now', function () { openMondayCall(); }));
      pop.appendChild(menuItem('Class Mode', function () { openClassModal(); }));
      pop.appendChild(menuItem('Topic Watch', function () { openWatchModal(); }));
      pop.appendChild(menuItem('Margin notes', function () { openMarginsModal(); }));
      pop.appendChild(menuItem('Look how far', function () { openLookback(''); }));
      pop.appendChild(menuItem('Learning settings', function () { openSettingsModal(); }));
      try {
        var zv = window.ZivoVoice;
        if (zv && typeof zv.toggleWhisper === 'function') {
          pop.appendChild(el('div', 'zl-menu-sep'));
          pop.appendChild(menuItem('Whisper Class', function () { zv.toggleWhisper(); }));
          if (typeof zv.openShadowCoach === 'function') pop.appendChild(menuItem('Shadow Coach', function () { zv.openShadowCoach(); }));
          if (typeof zv.openWalkRecall === 'function') pop.appendChild(menuItem('Walk and Recall', function () { zv.openWalkRecall(); }));
          if (typeof zv.openRecap === 'function') pop.appendChild(menuItem('Two-Host Recap', function () { zv.openRecap(); }));
          if (typeof zv.openSayExam === 'function') pop.appendChild(menuItem('Say-It Exam', function () { zv.openSayExam(); }));
          if (typeof zv.openJot === 'function') pop.appendChild(menuItem('Jot a thought', function () { zv.openJot(); }));
        }
      } catch (e) {}
    }, { label: 'Study tools', cls: 'zl-menu' });
  }
  function openFilePick(accept, onFile) {
    try {
      var inp = document.createElement('input');
      inp.type = 'file';
      if (accept) inp.accept = accept;
      inp.className = 'zl-sr';
      inp.setAttribute('tabindex', '-1');
      inp.setAttribute('aria-hidden', 'true');
      inp.addEventListener('change', function () {
        var f = inp.files && inp.files[0] ? inp.files[0] : null;
        try { if (inp.parentNode) inp.parentNode.removeChild(inp); } catch (e) {}
        if (f) { try { onFile(f); } catch (e) {} }
      });
      document.body.appendChild(inp);
      inp.click();
    } catch (e) {}
  }
  function runStudyTool(tool) {
    if (!tool) return;
    if (tool.kind === 'whiteboard' || tool.kind === 'ink') {
      try {
        var ev = new CustomEvent('zl-whiteboard-open', { detail: { kind: tool.kind, prompt: tool.prompt }, cancelable: true, bubbles: true });
        document.dispatchEvent(ev);
      } catch (e) {}
      return;
    }
    if (tool.kind === 'label') {
      try {
        var ev = new CustomEvent('zl-label-diagram-open', { detail: { kind: tool.kind, prompt: tool.prompt }, cancelable: true, bubbles: true });
        document.dispatchEvent(ev);
      } catch (e) {}
      return;
    }
    var cap = api('capture_action', { kind: tool.kind });
    function promptFrom(d) {
      var p = (d && typeof d.prompt === 'string' && d.prompt.trim()) ? d.prompt.trim() : tool.prompt;
      return p;
    }
    if (tool.file) {
      openFilePick(tool.accept || '', function (file) {
        cap.then(function (d) {
          var prompt = promptFrom(d);
          var mu = window.ZivoUpload;
          var upload = (mu && typeof mu.addFiles === 'function') ? Promise.resolve(mu.addFiles([file])) : Promise.resolve();
          upload.catch(function () {}).then(function () { ask(prompt); });
        });
      });
    } else {
      cap.then(function (d) { ask(promptFrom(d)); });
    }
  }

  /* -- Session cards above thread ------------------------------------- */
  function isFreshChat() {
    var th = thread();
    if (!th) return true;
    return !th.querySelector('.msg.user, .msg.ai');
  }
  function threeThings() {
    var raw = state && state.three_things;
    var arr = null;
    if (Array.isArray(raw)) arr = raw;
    else if (raw && typeof raw === 'object' && Array.isArray(raw.items)) arr = raw.items;
    if (!arr) return [];
    return arr.map(function (it, i) {
      if (it && typeof it === 'object') return { text: safeText(it.text || it.label || it.title || it.prompt || '', 200), done: !!it.done };
      return { text: safeText(it, 200), done: false };
    }).filter(function (it) { return !!it.text; });
  }
  function threeDoneFlags(list) {
    var rawDone = state && (state.three_things_done || state.three_done);
    if (Array.isArray(rawDone)) return list.map(function (it, i) { return it.done || !!rawDone[i]; });
    return list.map(function (it) { return !!it.done; });
  }
  function parkedItems() {
    var p = state && state.parked;
    if (!Array.isArray(p)) return [];
    return p.filter(function (it) { return it && typeof it === 'object' && (it.question || it.text || it.q); });
  }
  function roughActive() {
    var rp = state && state.rough_patch;
    if (!rp) return false;
    if (typeof rp === 'object') {
      if (rp.active === false) return false;
      if (rp.active === true) return true;
      var keys = Object.keys(rp);
      return keys.length > 0;
    }
    return true;
  }
  function sessionCard(cls, title, text) {
    var card = el('div', 'zl-session-card ' + (cls || ''));
    if (title) card.appendChild(el('div', 'zl-session-title', title));
    if (text) card.appendChild(el('p', 'zl-session-text', text));
    return card;
  }
  function renderSession() {
    var box = document.getElementById('zl-session');
    if (!box) return;
    box.textContent = '';
    if (!isTutorPage()) { box.hidden = true; return; }

    /* Three Things */
    try {
      if (!ui.threeDismissed) {
        var items = threeThings();
        var flags = threeDoneFlags(items);
        if (ui.threeEdit) {
          var c = sessionCard('zl-3things', 'Three Things', 'By the end I can explain...');
          var inputs = [];
          for (var i = 0; i < 3; i++) {
            var inp = el('input', 'zl-input');
            inp.type = 'text';
            inp.value = items[i] ? items[i].text : '';
            inp.placeholder = 'Thing ' + (i + 1);
            inp.setAttribute('aria-label', 'Three things goal ' + (i + 1));
            inputs.push(inp);
            c.appendChild(inp);
          }
          var row = el('div', 'zl-actions-row');
          row.appendChild(btn('Save', 'zl-btn is-primary', function () {
            var vals = inputs.map(function (x) { return x.value.trim(); }).filter(Boolean);
            if (!vals.length) { toast('Add at least one thing.'); return; }
            api('three_things', { items: vals }).then(function () { ui.threeEdit = false; refreshState().then(renderSession); });
          }));
          row.appendChild(btn('Cancel', 'zl-btn', function () { ui.threeEdit = false; renderSession(); }));
          c.appendChild(row);
          box.appendChild(c);
        } else if (!items.length) {
          var c0 = sessionCard('', 'Three Things');
          c0.appendChild(el('p', 'zl-session-text', 'Pick 3 things you want to be able to explain today.'));
          var r0 = el('div', 'zl-actions-row');
          r0.appendChild(btn("Set today's 3 things", 'zl-btn is-sm', function () { ui.threeEdit = true; renderSession(); }));
          r0.appendChild(btn('Suggest 3 for me', 'zl-link-btn', function () {
            api('three_things', { auto: true }).then(function () { refreshState().then(renderSession); });
          }));
          c0.appendChild(r0);
          box.appendChild(c0);
        } else {
          var doneCount = flags.filter(Boolean).length;
          var c1 = sessionCard('zl-3things', 'Three Things - ' + doneCount + ' of ' + items.length + ' done', '');
          var list = el('ul', 'zl-check-list');
          items.forEach(function (it, idx) {
            var li = el('li', 'zl-check-item' + (flags[idx] ? ' is-done' : ''));
            var lab = el('label', 'zl-check-label');
            var cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.checked = !!flags[idx];
            cb.setAttribute('aria-label', it.text);
            cb.addEventListener('change', function () {
              api('three_thing_toggle', { index: idx }).then(function () { refreshState().then(renderSession); });
            });
            lab.appendChild(cb);
            lab.appendChild(el('span', '', it.text));
            li.appendChild(lab);
            list.appendChild(li);
          });
          c1.appendChild(list);
          var r1 = el('div', 'zl-actions-row');
          r1.appendChild(btn('Edit', 'zl-btn is-sm', function () { ui.threeEdit = true; renderSession(); }));
          if (doneCount >= items.length) {
            r1.appendChild(btn('Hide', 'zl-btn is-sm', function () { ui.threeDismissed = true; renderSession(); }));
          }
          c1.appendChild(r1);
          box.appendChild(c1);
        }
      }
    } catch (e) {}

    /* Two-Tap Check-In */
    try {
      var energy = state && state.energy ? String(state.energy) : '';
      if (!energy && !ui.checkinSkipped) {
        var ci = sessionCard('zl-checkin', 'Quick check-in', 'How is your energy right now?');
        var crow = el('div', 'zl-chip-row');
        [['fumes', 'Running on fumes'], ['steady', 'Steady'], ['sharp', 'Sharp']].forEach(function (pair) {
          crow.appendChild(btn(pair[1], 'zl-chip zl-chip-btn', function () {
            state.energy = pair[0];
            api('checkin', { energy: pair[0] }).then(function () { refreshState(); });
            renderSession();
          }, { ariaLabel: 'Energy: ' + pair[1] }));
        });
        crow.appendChild(btn('Skip', 'zl-link-btn', function () { ui.checkinSkipped = true; renderSession(); }));
        ci.appendChild(crow);
        box.appendChild(ci);
      }
    } catch (e) {}

    /* One Block */
    try {
      if (ui.block && ui.block.plan) {
        var plan = ui.block.plan;
        var idx = clamp(ui.blockIndex || 0, 0, Math.max(0, asArray(plan.steps).length - 1));
        var bc = sessionCard('zl-block-card', 'One Block: ' + safeText(plan.title || '15 minutes', 80), (plan.minutes ? String(plan.minutes) + ' min' : '15 min') + ' - step ' + (idx + 1) + ' of ' + Math.max(1, asArray(plan.steps).length));
        var steps = asArray(plan.steps);
        if (steps[idx]) {
          bc.appendChild(el('p', 'zl-session-text', safeText(steps[idx].label || steps[idx].title || 'Next step', 120) + (steps[idx].minutes ? ' (' + steps[idx].minutes + ' min)' : '')));
          var bActs = el('div', 'zl-actions-row');
          bActs.appendChild(btn('Do this step', 'zl-btn is-primary is-sm', function () {
            var p = steps[idx].prompt || steps[idx].label || '';
            try { api('block_step', { index: idx }); } catch (e) {}
            if (p) ask(p);
          }));
          if (idx + 1 < steps.length) {
            bActs.appendChild(btn('Next step', 'zl-btn is-sm', function () { ui.blockIndex = idx + 1; try { api('block_step', { index: idx + 1 }); } catch (e) {} renderSession(); }));
          } else {
            bActs.appendChild(btn('Finish block', 'zl-btn is-sm', function () { ui.block = null; renderSession(); toast('Block complete'); }));
          }
          bActs.appendChild(btn('Close', 'zl-link-btn', function () { ui.block = null; renderSession(); }));
          bc.appendChild(bActs);
        }
        box.appendChild(bc);
      } else {
        var bStart = sessionCard('zl-block-start', 'One Block', 'A ready 15-minute plan: warm-up, new idea, teach-back.');
        var bsRow = el('div', 'zl-actions-row');
        bsRow.appendChild(btn('Plan 15 min', 'zl-btn is-sm', function () { openBlockModal(); }));
        bStart.appendChild(bsRow);
        box.appendChild(bStart);
      }
    } catch (e) {}

    /* Rough Patch */
    try {
      if (roughActive()) {
        var rp = state.rough_patch;
        var key = '';
        try { key = JSON.stringify(rp).slice(0, 120); } catch (e) { key = String(rp); }
        if (key !== ui.roughKey) {
          ui.roughKey = key;
          ui.roughChoice = '';
          ui.roughFollowup = '';
          ui.roughReframe = '';
          if (ui.roughInterval) { clearInterval(ui.roughInterval); ui.roughInterval = 0; }
        }
        var rc = sessionCard('zl-rough', 'Rough patch. Let us slow this down.', '');
        var msg = '';
        var reframe = '';
        if (typeof rp === 'string') msg = rp;
        else if (rp && typeof rp === 'object') {
          msg = safeText(rp.message || rp.text || rp.note || '', 240);
          reframe = safeText(rp.reframe || rp.evidence || rp.reminder || '', 240);
        }
        if (msg) rc.appendChild(el('p', 'zl-session-text', msg));
        if (!ui.roughChoice) {
          rc.appendChild(el('p', 'zl-session-text', 'Pick one. No pressure, no score.'));
          var rrow = el('div', 'zl-chip-row');
          [['breathe', '20-second breather'], ['hint', 'Smallest hint'], ['easier', 'Easier on-ramp']].forEach(function (pair) {
            rrow.appendChild(btn(pair[1], 'zl-chip zl-chip-btn', function () { chooseRough(pair[0], reframe); }));
          });
          rc.appendChild(rrow);
        } else {
          if (ui.roughChoice === 'breathe') {
            var timerEl = el('div', 'zl-rough-timer', ui.roughRemaining > 0 ? ('Breathe in and out. ' + ui.roughRemaining + 's') : 'Nice. Ready when you are.');
            rc.appendChild(timerEl);
            ui.roughTimerEl = timerEl;
            rc.appendChild(el('p', 'zl-session-text', reframe || 'You have already done hard things in this chat. One step at a time.'));
          } else {
            rc.appendChild(el('p', 'zl-session-text', ui.roughFollowup || (ui.roughChoice === 'hint' ? 'Take the smallest next step. Ask for one hint when ready.' : 'Let us start from something easier and build back up.')));
            if (ui.roughFollowup) {
              var rrow2 = el('div', 'zl-actions-row');
              rrow2.appendChild(btn('Use this', 'zl-btn is-sm', function () { ask(ui.roughFollowup); }));
              rc.appendChild(rrow2);
            }
          }
          var rrow3 = el('div', 'zl-actions-row');
          rrow3.appendChild(btn('Back to it', 'zl-btn is-sm', function () { ui.threeDismissed = ui.threeDismissed; ui.roughDismissedKey = key; renderSession(); }));
          rc.appendChild(rrow3);
        }
        if (ui.roughDismissedKey !== key) box.appendChild(rc);
      }
    } catch (e) {}

    /* Parked opener on a fresh chat */
    try {
      var parked = parkedItems();
      if (parked.length && isFreshChat() && !ui.parkedDismissed) {
        var first = parked[0];
        var q = safeText(first.question || first.text || first.q || '', 220);
        var why = safeText(first.why || first.reason || '', 120);
        var pc = sessionCard('zl-parked', 'Parked from last time', q);
        if (why) pc.appendChild(el('p', 'zl-session-meta', 'Why: ' + why));
        var prow = el('div', 'zl-actions-row');
        prow.appendChild(btn('Answer it now', 'zl-btn is-primary is-sm', function () {
          var id = first.id;
          api('park_action', { id: id, action: 'answer' }).then(function () { ask(q); });
        }));
        prow.appendChild(btn('Not today', 'zl-btn is-sm', function () {
          ui.parkedDismissed = true;
          api('park_action', { id: first.id, action: 'dismiss' }).then(function () { refreshState(); });
          renderSession();
        }));
        if (parked.length > 1) prow.appendChild(el('span', 'zl-session-meta', '+' + (parked.length - 1) + ' more parked'));
        pc.appendChild(prow);
        box.appendChild(pc);
      }
    } catch (e) {}

    /* Recall card */
    try {
      var rec = state && state.recall && typeof state.recall === 'object' ? state.recall : null;
      if (rec && rec.question && !ui.recallDone) {
        var rq = safeText(rec.question, 220);
        var rc2 = sessionCard('zl-recall', 'Remember this from earlier?', rq);
        var rIn = el('input', 'zl-input');
        rIn.type = 'text';
        rIn.placeholder = 'Your answer';
        rIn.setAttribute('aria-label', 'Recall answer');
        var feedback = el('p', 'zl-session-meta', '');
        rc2.appendChild(rIn);
        var rr = el('div', 'zl-actions-row');
        rr.appendChild(btn('Check', 'zl-btn is-primary is-sm', function () {
          var ans = rIn.value.trim();
          if (!ans) { rIn.focus(); return; }
          api('recall_answer', { answer: ans }).then(function (d) {
            if (!d || d.ok === false) { feedback.textContent = errText(d, 'Could not check that right now.'); return; }
            var ok = !!d.correct;
            feedback.textContent = ok ? 'Correct. ' + (d.expected ? 'Expected: ' + d.expected : '') : ('Not quite. Expected: ' + safeText(d.expected || d.answer || '', 160));
            feedback.className = 'zl-session-meta ' + (ok ? 'zl-ok' : 'zl-bad');
            ui.recallDone = true;
            refreshState();
          });
        }));
        rr.appendChild(btn('Snooze', 'zl-link-btn', function () {
          ui.recallDone = true;
          api('recall_snooze', {}).then(function () { refreshState(); });
          renderSession();
        }));
        rc2.appendChild(rr);
        rc2.appendChild(feedback);
        box.appendChild(rc2);
      }
    } catch (e) {}

    box.hidden = !box.children.length;
  }
  function chooseRough(choice, reframe) {
    ui.roughChoice = choice;
    api('rough_choice', { choice: choice }).then(function (d) {
      ui.roughFollowup = safeText((d && (d.followup || d.prompt || d.message)) || '', 300);
      renderSession();
    });
    if (choice === 'breathe') {
      ui.roughRemaining = 20;
      if (ui.roughInterval) clearInterval(ui.roughInterval);
      ui.roughInterval = setInterval(function () {
        ui.roughRemaining -= 1;
        if (ui.roughTimerEl) ui.roughTimerEl.textContent = ui.roughRemaining > 0 ? ('Breathe in and out. ' + ui.roughRemaining + 's') : 'Nice. Ready when you are.';
        if (ui.roughRemaining <= 0) { clearInterval(ui.roughInterval); ui.roughInterval = 0; }
      }, 1000);
    }
    renderSession();
  }
  function openBlockModal() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Loading your 15-minute block...'));
    var ctx = openModal({ title: 'One Block', kicker: 'A 15-minute plan', body: wrap });
    api('block_get', { auto: true }).then(function (d) {
      if (modalCtx !== ctx) return;
      var plan = (d && d.block && typeof d.block === 'object') ? d.block : (d && (d.plan || (d.title || d.steps) ? d : null));
      wrap.textContent = '';
      if (!plan) {
        wrap.appendChild(el('p', 'zl-card-text', 'Could not build a block right now. Try again in a moment.'));
        wrap.appendChild(btn('Retry', 'zl-btn', function () { openBlockModal(); }));
        return;
      }
      var title = safeText(plan.title || 'Your 15-minute block', 100);
      var minutes = toInt(plan.minutes, 15);
      wrap.appendChild(el('div', 'zl-modal-sub', title + ' - ' + minutes + ' min'));
      var steps = asArray(plan.steps);
      if (steps.length) {
        var ol = el('ol', 'zl-step-list');
        steps.forEach(function (st, i) {
          var li = el('li', 'zl-step-item');
          li.appendChild(el('span', 'zl-step-time', (st && st.minutes ? st.minutes + ' min' : 'Step ' + (i + 1))));
          li.appendChild(el('span', 'zl-step-label', safeText(st && (st.label || st.title) || ('Step ' + (i + 1)), 100)));
          if (st && st.prompt) li.appendChild(el('span', 'zl-step-prompt', safeText(st.prompt, 160)));
          ol.appendChild(li);
        });
        wrap.appendChild(ol);
      } else {
        wrap.appendChild(el('p', 'zl-card-text', 'No steps came back for this block. You can still ask for a warm-up, one new idea and a teach-back.'));
      }
      var row = el('div', 'zl-actions-row');
      row.appendChild(btn('Start block', 'zl-btn is-primary', function () {
        ui.block = { plan: { title: title, minutes: minutes, steps: steps } };
        ui.blockIndex = 0;
        ctx.close();
        renderSession();
        try { api('block_step', { index: 0 }); } catch (e) {}
        var p0 = steps[0] && (steps[0].prompt || steps[0].label);
        if (p0) ask(p0);
      }));
      row.appendChild(btn('Not now', 'zl-btn', function () { ctx.close(); }));
      wrap.appendChild(row);
    });
  }
  function renderCallCard() {
    var wrap = composerWrap();
    if (!wrap) return;
    var existing = document.getElementById('zl-call-card');
    var show = !!(ui.callDue && !ui.callDismissed && isTutorPage());
    if (!show) { if (existing && existing.parentNode) existing.parentNode.removeChild(existing); return; }
    if (existing) return;
    var card = el('div', 'zl-call-card');
    card.id = 'zl-call-card';
    card.setAttribute('role', 'region');
    card.setAttribute('aria-label', 'Monday Call ready');
    var txt = el('div', 'zl-call-copy');
    txt.appendChild(el('b', '', 'Monday Call ready'));
    var sub = (typeof ui.callDue === 'object' && ui.callDue && ui.callDue.due_count) ? (' - ' + ui.callDue.due_count + ' questions') : '';
    txt.appendChild(el('span', '', 'A 3-minute voice check-in on last week' + sub));
    card.appendChild(txt);
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Start now', 'zl-btn is-primary is-sm', function () { openMondayCall(); }));
    row.appendChild(btn('Later', 'zl-link-btn', function () { ui.callDismissed = true; renderCallCard(); }));
    card.appendChild(row);
    var comp = composerEl();
    if (comp && comp.parentNode === wrap) wrap.insertBefore(card, comp); else wrap.appendChild(card);
  }
  function checkMondayStatus() {
    if (!sid()) return;
    api('monday_status', {}).then(function (d) {
      if (!d || d.ok === false) return;
      var due = !!(d.due || d.ready || (d.status && d.status.due));
      ui.callDue = due ? (d.status && typeof d.status === 'object' ? Object.assign({}, d, d.status) : d) : null;
      if (!due) ui.callDismissed = false;
      renderCallCard();
    });
  }

  /* -- Wrap up / Exit ticket ------------------------------------------ */
  function ticketFields(t) {
    t = (t && typeof t === 'object') ? t : {};
    var ticket = t.ticket && typeof t.ticket === 'object' ? t.ticket : ((t.exit_ticket && typeof t.exit_ticket === 'object') ? t.exit_ticket : t);
    var lines = Array.isArray(ticket.lines) ? ticket.lines : (Array.isArray(t.lines) ? t.lines : []);
    var can = pickObj(ticket, ['you_can_now', 'can_now', 'you_can', 'can', 'know', 'landed']);
    var shaky = pickObj(ticket, ['still_shaky', 'shaky', 'wobbly']);
    var next = pickObj(ticket, ['next_time', 'next_time_start', 'next', 'start_with', 'revisit']);
    function lineText(v) {
      if (Array.isArray(v)) return v.map(function (x) { return safeText(x, 140); }).filter(Boolean).join('; ');
      return safeText(v || '', 240);
    }
    return [lineText(can || lines[0] || ''), lineText(shaky || lines[1] || ''), lineText(next || lines[2] || '')];
  }
  function openWrapUp() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Building your bookmark...'));
    var ctx = openModal({ title: 'Leave a bookmark', kicker: 'Where we landed', body: wrap });
    api('exit_get', {}).then(function (d) {
      if (modalCtx !== ctx) return;
      wrap.textContent = '';
      var vals = ticketFields(d);
      wrap.appendChild(el('p', 'zl-card-text', 'A short note for your future self. Edit anything, or save as it is.'));
      var fields = [
        { label: 'What we covered', value: vals[0], placeholder: 'One thing we worked through' },
        { label: 'Your words / still wobbly', value: vals[1], placeholder: 'Something to revisit, if anything' },
        { label: 'Next time', value: vals[2], placeholder: 'What to start with next time' }
      ];
      var inputs = [];
      fields.forEach(function (f) {
        var lw = el('label', 'zl-field');
        lw.appendChild(el('span', 'zl-label', f.label));
        var inp = el('input', 'zl-input');
        inp.type = 'text';
        inp.value = f.value || '';
        inp.placeholder = f.placeholder;
        lw.appendChild(inp);
        wrap.appendChild(lw);
        inputs.push(inp);
      });
      var status = el('p', 'zl-form-status', '');
      wrap.appendChild(status);
      var row = el('div', 'zl-actions-row');
      row.appendChild(btn('Save for next time', 'zl-btn is-primary', function (ev, b) {
        var lines = inputs.map(function (x) { return x.value.trim(); });
        if (!lines.some(Boolean)) { status.textContent = 'Fill in at least one line first.'; return; }
        markBusy(b, true, 'Saving...');
        api('exit_save', { lines: lines }).then(function (res) {
          markBusy(b, false);
          if (res && res.ok === false) { status.textContent = errText(res, 'Could not save your bookmark.'); return; }
          status.textContent = 'Saved for next time. Zivo will remember where you stopped.';
          toast('Saved for next time');
          refreshState();
          try { if (window.ZivoCompanion && typeof ZivoCompanion.refresh === 'function') ZivoCompanion.refresh(); } catch (e) {}
          var closeB = btn('Done', 'zl-btn', function () { ctx.close(); });
          row.textContent = '';
          row.appendChild(closeB);
        });
      }));
      row.appendChild(btn('Cancel', 'zl-btn', function () { ctx.close(); }));
      wrap.appendChild(row);
    });
  }

  /* -- Spec editor modal ---------------------------------------------- */
  function renderSpecGrade(container, g) {
    container.textContent = '';
    g = (g && typeof g === 'object') ? (g.grade && typeof g.grade === 'object' ? g.grade : (g.spec && typeof g.spec === 'object' && (g.spec.predicted_pct !== undefined || g.spec.predicted_band) ? g.spec : g)) : {};
    var pct = pickObj(g, ['predicted_pct', 'predicted', 'pct']);
    var band = pickObj(g, ['predicted_band', 'band', 'grade']);
    var conf = pickObj(g, ['confidence', 'confidence_band', 'certainty']);
    var gap = pickObj(g, ['gap_to_next', 'gap', 'next_gap']);
    var days = pickObj(g, ['days_left', 'days']);
    var hasAny = (pct !== null || band !== null || conf !== null || gap !== null || asArray(g.bands).length || asArray(g.topic_breakdown).length);
    if (!hasAny) { container.appendChild(el('p', 'zl-form-status', 'Save your exam settings to see a predicted grade.')); return; }
    var card = el('div', 'zl-grade-card');
    var big = el('div', 'zl-grade-big');
    if (band !== null) big.appendChild(el('span', 'zl-grade-band', safeText(band, 40)));
    if (pct !== null) big.appendChild(el('span', 'zl-grade-pct', String(pct) + '%'));
    card.appendChild(big);
    var meta = el('div', 'zl-grade-meta');
    if (conf !== null) meta.appendChild(el('span', 'zl-chip zl-chip-soft', 'Confidence: ' + safeText(typeof conf === 'object' ? (conf.label || conf.band || '') : conf, 40)));
    if (gap !== null) meta.appendChild(el('span', 'zl-chip zl-chip-soft', 'Gap to next: ' + (typeof gap === 'object' ? safeText(gap.label || gap.points || '', 40) : String(gap))));
    if (days !== null && days !== undefined) meta.appendChild(el('span', 'zl-chip zl-chip-soft', String(days) + ' days left'));
    card.appendChild(meta);
    var bands = asArray(g.bands);
    if (bands.length) {
      var bRow = el('div', 'zl-chip-row');
      bands.forEach(function (b) {
        if (!b) return;
        var label = typeof b === 'string' ? b : safeText(b.label || b.band || b.grade || '', 40);
        if (!label) return;
        var chip = el('span', 'zl-chip' + (String(label) === String(band) ? ' is-active' : ''), label);
        bRow.appendChild(chip);
      });
      card.appendChild(bRow);
    }
    var tb = asArray(g.topic_breakdown || g.topics);
    if (tb.length) {
      card.appendChild(el('div', 'zl-label', 'Topic breakdown'));
      var ul = el('ul', 'zl-bar-list');
      tb.forEach(function (t) {
        if (!t || typeof t !== 'object') return;
        var name = safeText(t.topic || t.name || t.label || '', 80);
        var val = pickObj(t, ['mastery_pct', 'pct', 'score', 'mastery', 'value']);
        var li = el('li', 'zl-bar-item');
        li.appendChild(el('span', 'zl-bar-label', name));
        var bar = el('span', 'zl-bar');
        var fill = el('span', 'zl-bar-fill');
        var num = Number(val);
        var width = isNaN(num) ? 0 : clamp(num > 1 ? num : num * 100, 0, 100);
        fill.style.width = width + '%';
        bar.appendChild(fill);
        li.appendChild(bar);
        li.appendChild(el('span', 'zl-bar-val', isNaN(num) ? '' : (Math.round(num > 1 ? num : num * 100) + '%')));
        ul.appendChild(li);
      });
      card.appendChild(ul);
    }
    container.appendChild(card);
  }
  function openSpecModal() {
    closePopover();
    var s = specFromState();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Tell Zivo your exam, board and date. Answers will use syllabus wording and a mark-scheme frame.'));
    var fields = {};
    [['board', 'Exam board', 'e.g. CBSE, AQA, Edexcel, AP'], ['subject', 'Subject and class', 'e.g. Class 10 Science, GCSE Maths'], ['tier', 'Tier (optional)', 'e.g. Foundation, Higher, Standard'], ['date', 'Exam date', '']].forEach(function (f) {
      var lw = el('label', 'zl-field');
      lw.appendChild(el('span', 'zl-label', f[1]));
      var inp = el('input', 'zl-input');
      inp.type = f[0] === 'date' ? 'date' : 'text';
      if (f[2]) inp.placeholder = f[2];
      inp.value = safeText(s[f[0]] || '', 60);
      lw.appendChild(inp);
      wrap.appendChild(lw);
      fields[f[0]] = inp;
    });
    var gradeHost = el('div', 'zl-grade-host');
    if (s.predicted_pct !== undefined || s.predicted_band !== undefined || s.bands) renderSpecGrade(gradeHost, s);
    else gradeHost.appendChild(el('p', 'zl-form-status', 'Save to see your predicted grade and confidence band.'));
    var status = el('p', 'zl-form-status', '');
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Save exam settings', 'zl-btn is-primary', function (ev, b) {
      var payload = {
        board: fields.board.value.trim(), subject: fields.subject.value.trim(),
        tier: fields.tier.value.trim(), date: fields.date.value.trim()
      };
      if (!payload.board && !payload.subject) { status.textContent = 'Add at least an exam board or subject.'; return; }
      markBusy(b, true, 'Predicting...');
      api('spec_set', payload).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { status.textContent = errText(d, 'Could not save those exam settings yet.'); return; }
        var grade = d.spec || d.grade || d;
        if (d.state && d.state.spec) grade = d.state.spec;
        renderSpecGrade(gradeHost, grade);
        refreshState();
        toast('Exam radar updated');
      });
    }));
    row.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(gradeHost);
    wrap.appendChild(status);
    wrap.appendChild(row);
    var ctx = openModal({ title: 'Exam radar', kicker: 'Spec mode', body: wrap });
  }

  /* -- Learning settings / prefs panel -------------------------------- */
  function savePref(key, val) {
    if (!prefs || typeof prefs !== 'object') prefs = {};
    prefs[key] = val;
    if (state && typeof state === 'object') state.prefs = prefs;
    ZL.prefs = prefs;
    applyBodyModes(prefs);
    var patch = {};
    patch[key] = val;
    return api('prefs_set', { prefs: patch }).then(function (d) {
      if (d && d.prefs && typeof d.prefs === 'object') {
        prefs = d.prefs; ZL.prefs = prefs; if (state) state.prefs = prefs; applyBodyModes(prefs);
      } else {
        refreshState();
      }
      return d;
    });
  }
  function openSettingsModal() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'These shape how Zivo teaches in chat. Change them any time.'));
    var listWrap = el('div', 'zl-toggle-list');
    PREF_TOGGLES.forEach(function (t) {
      var key = t[0], label = t[1], desc = t[2];
      var lw = el('label', 'zl-toggle');
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = !!prefs[key];
      cb.addEventListener('change', function () { savePref(key, cb.checked); });
      lw.appendChild(cb);
      var tx = el('span', 'zl-toggle-text');
      tx.appendChild(el('b', '', label));
      tx.appendChild(el('small', '', desc));
      lw.appendChild(tx);
      listWrap.appendChild(lw);
    });
    wrap.appendChild(listWrap);
    var apWrap = el('label', 'zl-toggle');
    var apCb = document.createElement('input');
    apCb.type = 'checkbox';
    var ap = (prefs.autopilot && typeof prefs.autopilot === 'object') ? prefs.autopilot : {};
    var apOn = !(ap.enabled === false || ap.auto === false || prefs.autopilot === false);
    apCb.checked = apOn;
    apCb.addEventListener('change', function () {
      var next = Object.assign({}, ap);
      next.enabled = apCb.checked;
      savePref('autopilot', next);
    });
    apWrap.appendChild(apCb);
    var apTx = el('span', 'zl-toggle-text');
    apTx.appendChild(el('b', '', 'Style autopilot'));
    apTx.appendChild(el('small', '', 'Learn which style works per subject and switch when results slip.'));
    apWrap.appendChild(apTx);
    wrap.appendChild(apWrap);

    var trickyWrap = el('div', 'zl-subblock');
    trickyWrap.appendChild(el('div', 'zl-label', 'Tricky words'));
    var trickyList = el('div', 'zl-tricky-list');
    trickyWrap.appendChild(trickyList);
    function renderTricky() {
      trickyList.textContent = '';
      var words = Array.isArray(state.tricky_words) ? state.tricky_words : (Array.isArray(prefs.tricky_words) ? prefs.tricky_words : []);
      if (!words.length) { trickyList.appendChild(el('p', 'zl-form-status', 'No tricky words saved yet.')); }
      else {
        var cRow = el('div', 'zl-chip-row');
        words.forEach(function (w) {
          var label = typeof w === 'string' ? w : safeText(w && (w.word || w.text || w.label) || '', 40);
          if (label) cRow.appendChild(el('span', 'zl-chip zl-chip-soft', label));
        });
        trickyList.appendChild(cRow);
      }
    }
    renderTricky();
    var trRow = el('div', 'zl-actions-row');
    var tIn = el('input', 'zl-input');
    tIn.type = 'text';
    tIn.placeholder = 'Add a tricky word';
    tIn.setAttribute('aria-label', 'Add a tricky word');
    trRow.appendChild(tIn);
    trRow.appendChild(btn('Add', 'zl-btn is-sm', function () {
      var w = tIn.value.trim();
      if (!w) return;
      tIn.value = '';
      api('tricky_add', { word: w }).then(function () { refreshState().then(renderTricky); });
    }));
    trRow.appendChild(btn('Clear all', 'zl-btn is-sm', function () {
      api('tricky_clear', {}).then(function () { refreshState().then(renderTricky); });
    }));
    trickyWrap.appendChild(trRow);
    wrap.appendChild(trickyWrap);
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(row);
    var ctx = openModal({ title: 'Learning settings', kicker: 'Preferences', body: wrap });
    var origRenderTricky = renderTricky;
    var unsub = onState(function () { try { origRenderTricky(); } catch (e) {} });
    var origClose = ctx.onClose;
    ctx.onClose = function () { try { unsub(); } catch (e) {} if (typeof origClose === 'function') origClose(); };
  }

  /* Reply mounting and lesson card --------------------------------- */
  function ensureToolbar(row) {
    if (!row) return null;
    var acts = row.querySelector('.reply-actions');
    if (!acts) {
      acts = el('div', 'reply-actions');
      var body = row.querySelector('.ai-body') || row;
      body.appendChild(acts);
    }
    return acts;
  }
  function toolbar(row) { return ensureToolbar(row); }
  function lessonKey(lesson) {
    if (!lesson) return 'none';
    try { return JSON.stringify(lesson); } catch (e) { return String(lesson); }
  }
  function renderLessonForRow(row) {
    if (!row) return;
    var wrap = row._zlLessonWrap || row.querySelector('[data-zl-lesson-wrap]');
    if (!wrap) return;
    var lesson = lessonForRow(row);
    if (lesson) row._zlLesson = lesson;
    wrap.textContent = '';
    row._zlHintBox = null;
    row._zlHintState = null;
    if (lesson && typeof lesson === 'object') {
      row.classList.add('has-zl-lesson');
      var practiceDup = row.querySelector('.reply-practice');
      if (practiceDup && practiceDup.parentNode) practiceDup.remove();
      // "Your turn" comes first so the learner tries the idea before navigation or closing.
      var inlineHost = el('div', 'zl-inline-host');
      try { renderInlineCards(inlineHost, row, lesson); } catch (e) {}
      if (inlineHost.children.length) {
        var tryCard = el('div', 'zl-try-host zl-try-card');
        tryCard.setAttribute('data-zl-try', '');
        var tryHead = el('div', 'zl-try-head');
        tryHead.appendChild(el('span', 'zl-kicker', 'Your turn'));
        tryHead.appendChild(el('span', 'zl-try-sub', 'One small check \u2014 no pressure.'));
        tryCard.append(tryHead, inlineHost);
        wrap.appendChild(tryCard);
      }
      // The closing note stays last: Today's idea, take this with you / In your words, one next move.
      var card = el('div', 'zl-card zl-lesson');
      var obj = safeText(lesson.objective || '', 240);
      if (obj) {
        var objEl = el('div', 'zl-objective');
        objEl.appendChild(el('span', 'zl-kicker', 'Today\'s idea'));
        objEl.appendChild(el('span', 'zl-objective-text', obj));
        card.appendChild(objEl);
      }
      try {
        var closing = buildKnowFooter(row, lesson);
        if (closing) card.appendChild(closing);
      } catch (e) {}
      try { card.appendChild(buildPrimaryStrip(row, lesson)); } catch (e) {}
      wrap.appendChild(card);
    } else {
      var primaryNo = buildPrimaryStrip(row, null);
      wrap.appendChild(primaryNo);
    }
    var hintBox = el('div', 'zl-hint-box');
    hintBox.hidden = true;
    wrap.appendChild(hintBox);
    row._zlHintBox = hintBox;
    wrap.hidden = false;
  }
  function lessonKeyPoints(lesson) {
    var out = [];
    var seen = {};
    function addList(list) {
      if (!Array.isArray(list)) return;
      list.forEach(function (x) {
        var s = safeText(x, 140);
        if (!s || seen[s.toLowerCase()]) return;
        seen[s.toLowerCase()] = true;
        out.push(s);
      });
    }
    if (lesson && typeof lesson === 'object') {
      addList(lesson.key_points);
      if (lesson.teach_back && typeof lesson.teach_back === 'object') addList(lesson.teach_back.key_points);
      if (lesson.transfer && typeof lesson.transfer === 'object') addList(lesson.transfer.key_points);
      if (lesson.remember && typeof lesson.remember === 'object' && lesson.remember.answer) addList([lesson.remember.answer]);
    }
    return out.slice(0, 3);
  }
  function buildKnowFooter(row, lesson) {
    var closing = el('div', 'zl-closing');
    closing.setAttribute('data-zl-closing', '');
    var proof = row && row._zlProof ? row._zlProof : null;
    var objective = lesson && lesson.objective ? safeText(lesson.objective, 220) : '';
    if (proof && proof.quote) {
      closing.appendChild(el('div', 'zl-closing-label', 'In your words'));
      var quote = el('blockquote', 'zl-in-your-words', '\u201c' + safeText(proof.quote, 180) + '\u201d');
      quote.setAttribute('aria-label', 'Your explanation, saved to proofs');
      closing.appendChild(quote);
      closing.appendChild(el('div', 'zl-in-your-words-rule'));
      closing.appendChild(el('span', 'zl-proof-stamp', 'Proved' + (proof.date ? ' \u00b7 ' + safeText(proof.date, 20) : '')));
    } else {
      closing.appendChild(el('div', 'zl-closing-label', 'Take this with you'));
      var line = el('p', 'zl-card-text');
      line.textContent = objective ? ('We worked through ' + objective + '.') : 'We worked through one idea together.';
      closing.appendChild(line);
      var know = lessonKeyPoints(lesson);
      var shaky = [];
      if (lesson && lesson.misconception && typeof lesson.misconception === 'object' && lesson.misconception.wrong) {
        shaky.push('Watch out: ' + safeText(lesson.misconception.wrong, 140));
      }
      if (row && row._zlSelfAssess && row._zlSelfAssess.status === 'not_yet') {
        shaky.push('You marked this as not yet solid.');
      }
      if (know.length || shaky.length) {
        var f = el('div', 'zl-know-footer');
        function col(label, items, cls, emptyText) {
          var c = el('div', 'zl-know-col ' + cls);
          c.appendChild(el('span', 'zl-know-label', label));
          if (items.length) {
            var ul = el('ul', 'zl-know-list');
            items.forEach(function (it) { ul.appendChild(el('li', '', it)); });
            c.appendChild(ul);
          } else {
            c.appendChild(el('span', 'zl-know-empty', emptyText));
          }
          return c;
        }
        f.appendChild(col('Keep in mind', know, 'is-know', 'One idea to carry forward.'));
        f.appendChild(col('Still wobbly', shaky, 'is-shaky', 'Nothing shaky so far.'));
        closing.appendChild(f);
      }
    }
    // One-tap self-assessment: honest memory input, not a verdict.
    var assess = row && row._zlSelfAssess ? row._zlSelfAssess : null;
    var assessRow = el('div', 'zl-self-assess');
    if (assess && assess.status) {
      var doneLabel = assess.status === 'solid' ? 'Feels solid' : (assess.status === 'not_yet' ? 'Not yet' : 'Not sure yet');
      assessRow.appendChild(el('span', 'zl-self-assess-done', 'Saved: ' + doneLabel));
    } else {
      assessRow.appendChild(el('span', 'zl-self-assess-label', 'Still wobbly?'));
      [['solid', 'Feels solid'], ['not_yet', 'Not yet'], ['unsure', 'Not sure yet']].forEach(function (pair) {
        var b = btn(pair[1], 'zl-self-assess-btn', function () {
          if (assessRow._zlBusy) return;
          assessRow._zlBusy = true;
          var payload = {
            session_id: typeof sid === 'function' ? sid() : (typeof sessionId === 'string' ? sessionId : ''),
            message_id: rowMessageId(row),
            topic: objective,
            title: objective,
            item_id: row && row._zlOpts && row._zlOpts.learningPathItemId ? row._zlOpts.learningPathItemId : '',
            status: pair[0]
          };
          row._zlSelfAssess = { status: pair[0], title: objective };
          var call = (window.ZivoCompanion && typeof window.ZivoCompanion.selfAssess === 'function')
            ? window.ZivoCompanion.selfAssess(payload)
            : api('teachback', {}).then(function () { return {}; });
          Promise.resolve(call).then(function () {
            assessRow._zlBusy = false;
            try { renderLessonForRow(row); } catch (e) {}
          });
        });
        assessRow.appendChild(b);
      });
      var keepWarmBtn = btn('Keep this warm', 'zl-self-assess-btn zl-keep-warm', function (ev, b) {
        if (!b || b.disabled) return;
        b.disabled = true;
        b.textContent = 'Kept warm';
        try {
          if (window.ZivoCompanion && typeof ZivoCompanion.keepWarm === 'function') {
            ZivoCompanion.keepWarm({
              topic: objective || 'this idea',
              title: objective || 'this idea',
              prompt: objective ? ('Quiz me on ' + objective + ' with one fresh question.') : 'Quiz me on this idea with one fresh question.',
              item_id: row && row._zlOpts && row._zlOpts.learningPathItemId ? row._zlOpts.learningPathItemId : '',
              session_id: typeof sid === 'function' ? sid() : (typeof sessionId === 'string' ? sessionId : '')
            }).then(function (d) {
              if (d && d.ok !== false) toast('I will keep this warm for later');
              else { b.disabled = false; b.textContent = 'Keep this warm'; }
            });
          }
        } catch (e) { b.disabled = false; b.textContent = 'Keep this warm'; }
      }, { ariaLabel: 'Keep this idea warm and offer a short review later' });
      assessRow.appendChild(keepWarmBtn);
    }
    closing.appendChild(assessRow);
    return closing;
  }
  function localHandoff(row, lesson) {
    var server = row && row._zlCompanion && row._zlCompanion.handoff ? row._zlCompanion.handoff : null;
    if (server && server.primary) return server;
    var primary = null, secondary = null;
    var lessonObj = lesson && typeof lesson === 'object' ? lesson : {};
    var hasCheck = ['cloze', 'pretest', 'predict', 'prereq', 'recall', 'transfer', 'remember', 'board', 'fading', 'rung', 'visual'].some(function (k) { return lessonObj[k]; });
    if (hasCheck) primary = { label: 'Try the check', action: 'focus-check' };
    else if (lessonObj.teach_back) primary = { label: 'Explain it back', action: 'teachback' };
    else if (document.querySelector('#thread .msg.ai:last-child .quiz')) primary = { label: 'Try the quick check', action: 'focus-quiz' };
    var lp = (typeof activeLearningPath !== 'undefined' && activeLearningPath) ? activeLearningPath : null;
    if (!primary && lp && Array.isArray(lp.next_steps) && lp.next_steps[0]) {
      var st = lp.next_steps[0];
      primary = { label: 'Continue: ' + safeText(st.title || 'next step', 60), action: 'path-next', title: st.title || '', prompt: st.prompt || '', item_id: st.id || '' };
    }
    if (!primary) primary = { label: 'Try one new example', action: 'example' };
    if ((primary.action === 'teachback' || primary.action === 'focus-check' || primary.action === 'focus-quiz') && lp && Array.isArray(lp.items)) {
      var nxt = (lp.next_steps && lp.next_steps[0]) || null;
      if (nxt) secondary = { label: 'Continue: ' + safeText(nxt.title || 'next step', 60), action: 'path-next', title: nxt.title || '', prompt: nxt.prompt || '', item_id: nxt.id || '' };
    }
    return { primary: primary, secondary: secondary };
  }
  function openHandMenu(row, anchor, lesson) {
    var hintBtn = null;
    openPopover(anchor, function (pop, close) {
      pop.classList.add('zl-menu');
      pop.setAttribute('role', 'menu');
      pop.setAttribute('aria-label', 'Need a hand?');
      pop.appendChild(el('div', 'zl-kicker', 'Need a hand?'));
      pop.appendChild(btn('One small hint', 'zl-triage-beat', function () {
        close();
        showHint(row, lesson, anchor);
      }));
      pop.appendChild(btn('Show the first step', 'zl-triage-beat', function () {
        close();
        showStuck(row, lesson, anchor);
      }));
      pop.appendChild(btn('Explain it another way', 'zl-triage-beat', function () {
        close();
        openStillFuzzy(anchor, lesson);
      }));
    }, { label: 'Need a hand?', cls: 'zl-menu' });
  }
  function buildPrimaryStrip(row, lesson) {
    var handoff = localHandoff(row, lesson);
    var primary = handoff && handoff.primary ? handoff.primary : { label: 'Try one new example', action: 'example' };
    var strip = el('div', 'zl-handoff zl-primary');
    strip.setAttribute('role', 'group');
    strip.setAttribute('aria-label', 'Next move');
    var primaryBtn = btn(primary.label || 'Continue', 'zl-handoff-primary', function (ev, b) {
      var action = primary.action || '';
      if (action === 'teachback') {
        openTeachback('teachback', { row: row, lesson: lesson, messageId: rowMessageId(row) });
      } else if (action === 'focus-check') {
        var target = row.querySelector('.zl-try-host input, .zl-try-host textarea, .zl-try-host button, .zl-try-host .zl-opt');
        if (target) { try { target.scrollIntoView({ block: 'center', behavior: 'smooth' }); target.focus({ preventScroll: false }); } catch (e) {} }
      } else if (action === 'focus-quiz') {
        var qz = row.querySelector('.quiz .quiz-option');
        if (qz) { try { qz.scrollIntoView({ block: 'center', behavior: 'smooth' }); qz.focus({ preventScroll: false }); } catch (e) {} }
      } else if (action === 'path-next') {
        var prompt = primary.prompt || (primary.title ? ('Teach me ' + primary.title + '.') : '');
        ask(prompt, primary.item_id || '');
      } else {
        ask('Give me one new example of this idea.');
      }
    });
    strip.appendChild(primaryBtn);
    if (handoff && handoff.secondary) {
      var sec = handoff.secondary;
      strip.appendChild(btn(sec.label || 'Continue', 'zl-handoff-secondary', function () {
        var prompt = sec.prompt || (sec.title ? ('Teach me ' + sec.title + '.') : 'Teach me the next step.');
        ask(prompt, sec.item_id || '');
      }));
    }
    strip.appendChild(btn('Need a hand?', 'zl-handoff-secondary', function (ev, b) { openHandMenu(row, b, lesson); }, { 'aria-label': 'Need a hand? Hint, first step or another explanation' }));
    strip.appendChild(btn('More', 'zl-handoff-more', function (ev, b) { openMoreMenu(row, b, lesson); }, { 'aria-label': 'More learning actions', 'aria-haspopup': 'menu' }));
    return strip;
  }
  function localHints(lesson, row) {
    var hs = [];
    if (lesson && Array.isArray(lesson.hints)) hs = lesson.hints.map(function (h) { return safeText(h, 240); }).filter(Boolean).slice(0, 4);
    if (!hs.length) {
      var obj = lesson && lesson.objective ? safeText(lesson.objective, 120) : plain(rowText(row)).slice(0, 120);
      hs = [
        'Notice: ' + (obj || 'what is the question really asking?'),
        'First move: write down what you already know and the one quantity or idea you need.',
        'Partial frame: try the next step with words first, then add the symbols or numbers.',
        'Full solve: walk through each step and check the last line against the question.'
      ];
    }
    return hs.slice(0, 4);
  }
  function showStuck(row, lesson, button) {
    if (!row) return;
    var box = row._zlHintBox || row.querySelector('.zl-hint-box');
    markBusy(button, true, 'One moment...');
    api('stuck', { message_id: rowMessageId(row) || undefined, objective: lesson && lesson.objective ? lesson.objective : undefined }).then(function (d) {
      markBusy(button, false);
      var r = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
      var text = safeText(r.followup || r.text || r.message || r.prompt || '', 400) || 'Let us take the first step together. What do you notice about the question first?';
      var chip = row.querySelector('.zl-stuck-note');
      if (!chip) {
        chip = el('div', 'zl-stuck-note');
        var primary = row.querySelector('.zl-primary');
        var anchorEl = box || primary;
        if (anchorEl && anchorEl.parentNode) anchorEl.parentNode.insertBefore(chip, anchorEl.nextSibling);
        else if (row._zlLessonWrap) row._zlLessonWrap.appendChild(chip);
      }
      chip.textContent = '';
      chip.appendChild(el('span', 'zl-kicker', 'First step'));
      chip.appendChild(el('p', 'zl-card-text', text));
    });
  }
  function showHint(row, lesson, button) {
    if (!row) return;
    var box = row._zlHintBox || row.querySelector('.zl-hint-box');
    if (!box) return;
    if (!row._zlHintState) row._zlHintState = { steps: [], index: 0, total: 4, local: localHints(lesson, row), done: false };
    var st = row._zlHintState;
    if (st.done || (st.steps.length && st.steps.length >= st.total)) return;
    markBusy(button, true, 'Hint...');
    api('hint_next', { message_id: rowMessageId(row) || undefined, lesson: lesson || undefined }).then(function (d) {
      markBusy(button, false);
      var r = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
      var rung = r.rung || r.hint || r.text || '';
      var idx = pickObj(r, ['index', 'rung_index', 'level']);
      var total = pickObj(r, ['total', 'max']);
      if (!rung) {
        var localIdx = st.steps.length;
        rung = st.local[localIdx] || st.local[st.local.length - 1];
        idx = localIdx;
      }
      if (total !== null && total !== undefined) st.total = Math.max(1, toInt(total, 4));
      st.steps.push(safeText(rung, 320));
      st.index = idx !== null && idx !== undefined ? toInt(idx, st.steps.length - 1) : (st.steps.length - 1);
      box.hidden = false;
      box.textContent = '';
      var head = el('div', 'zl-hint-head');
      head.appendChild(el('span', 'zl-kicker', 'Hint ' + st.steps.length + ' of ' + st.total));
      if (r.solved_with) head.appendChild(el('span', 'zl-chip zl-chip-soft', 'Solved with ' + safeText(r.solved_with, 40) + ' hints'));
      head.appendChild(btn('Reset', 'zl-link-btn zl-hint-reset', function () {
        api('hint_reset', { message_id: rowMessageId(row) || undefined });
        st.steps = []; st.index = 0; st.done = false;
        box.hidden = true; box.textContent = '';
        button.disabled = false; button.textContent = 'Hint';
      }, { ariaLabel: 'Reset the hint ladder' }));
      box.appendChild(head);
      var ul = el('ul', 'zl-hint-list');
      st.steps.forEach(function (s) { ul.appendChild(el('li', '', s)); });
      box.appendChild(ul);
      if (st.steps.length >= st.total) {
        st.done = true;
        button.disabled = true;
        button.textContent = 'All hints shown';
      } else {
        button.textContent = 'Next hint (' + (st.steps.length + 1) + ' of ' + st.total + ')';
      }
    });
  }
  function localBeats(text) {
    var raw = String(text || '').replace(/\s+/g, ' ').trim();
    var parts = splitSentences(raw);
    if (parts.length < 2) parts = raw.split(/\s*[\n;]\s*/);
    var out = [];
    parts.forEach(function (p) {
      var s = safeText(p.trim(), 80);
      if (s.length >= 8) out.push(s);
    });
    return out.slice(0, 4);
  }
  function lostTriage(row, anchor) {
    var text = rowText(row);
    api('lost_triage', { text: text, message_id: rowMessageId(row) || undefined }).then(function (d) {
      var beats = asArray(d && (d.beats || (d.result && d.result.beats)));
      if (!beats.length) beats = localBeats(text);
      beats = beats.map(function (b) { return safeText(b, 100); }).filter(Boolean).slice(0, 5);
      openPopover(anchor, function (pop, close) {
        pop.classList.add('zl-triage-pop');
        pop.appendChild(el('div', 'zl-kicker', "I'm lost"));
        pop.appendChild(el('p', 'zl-pop-text', 'Pick the part that broke. Zivo will repair just that step.'));
        beats.forEach(function (b) {
          pop.appendChild(btn(b, 'zl-triage-beat', function () {
            close();
            ask("I'm lost. Please repair just this step: " + b);
          }));
        });
        pop.appendChild(btn('All of it', 'zl-triage-beat is-alt', function () {
          close();
          ask("I'm lost. Start again from the very beginning, one small step at a time, and check me after the first step.");
        }));
        pop.appendChild(btn('Not sure which', 'zl-triage-beat is-alt', function () {
          close();
          ask("I'm lost and not sure which step broke. Ask me one quick A/B question to find the broken step.");
        }));
      }, { label: 'Pick the step that broke' });
    });
  }
  function openMoreMenu(row, anchor, lesson) {
    var mid = rowMessageId(row);
    openPopover(anchor, function (pop) {
      pop.classList.add('zl-menu');
      pop.setAttribute('role', 'menu');
      pop.setAttribute('aria-label', 'More learning actions');
      pop.appendChild(menuItem('Park it for later', function () { openParkModal(row, lesson); }));
      pop.appendChild(menuItem('Explain it another way', function () { openStillFuzzy(anchor, lesson); }));
      pop.appendChild(menuItem('Explain it simply', function () { openTeachback('feynman', { row: row, lesson: lesson, messageId: mid }); }));
      pop.appendChild(menuItem('Add a margin note', function () { openMarginCompose(row); }));
      if (lesson && lesson.defend) pop.appendChild(menuItem('Answer a challenge', function () { openTeachback('defend', { row: row, lesson: lesson, messageId: mid }); }));
      if (lesson && lesson.viva) pop.appendChild(menuItem('Viva practice', function () { openTeachback('viva', { row: row, lesson: lesson, messageId: mid }); }));
      pop.appendChild(menuItem('Spot the mistake', function () { openTeachback('flaw', { row: row, lesson: lesson, messageId: mid }); }));
      pop.appendChild(menuItem('Grade my draft', function () { openTeachback('mark', { row: row, lesson: lesson, messageId: mid }); }));
      pop.appendChild(menuItem('Look how far', function () { openLookback(lesson && lesson.objective ? lesson.objective : '', row); }));
      pop.appendChild(menuItem('Send a postcard', function () { openPostcardModal(row, lesson); }));
      pop.appendChild(menuItem('Why this now?', function () { showWhy(anchor, row, lesson); }));
    }, { label: 'More learning actions', cls: 'zl-menu' });
  }
  function openStillFuzzy(anchor, lesson) {
    openPopover(anchor, function (pop, close) {
      pop.classList.add('zl-menu');
      pop.appendChild(el('div', 'zl-kicker', 'Still fuzzy?'));
      pop.appendChild(el('p', 'zl-pop-text', 'Zivo will switch how it explains, not repeat the same words.'));
      STILL_FUZZY.forEach(function (pair) {
        pop.appendChild(btn(pair[0], 'zl-triage-beat', function () {
          close();
          ask("I'm still fuzzy on that. " + pair[1]);
        }, { ariaLabel: 'Explain it again as: ' + pair[0] }));
      });
    }, { label: 'Still fuzzy re-encode' });
  }
  function showWhy(anchor, row, lesson) {
    var mid = rowMessageId(row);
    api('why_this', { message_id: mid || undefined }).then(function (d) {
      var rows = asArray(d && (d.context_used || (d.result && d.result.context_used)));
      if (!rows.length && state && state.context_by_message && mid && Array.isArray(state.context_by_message[mid])) rows = state.context_by_message[mid];
      if (!rows.length && state && Array.isArray(state.context_used)) rows = state.context_used;
      if (!rows.length && lesson && lesson.why) rows = [{ kind: 'teaching move', label: 'Why this visual', detail: safeText(lesson.why, 240) }];
      openPopover(anchor, function (pop) {
        pop.classList.add('zl-provenance-pop');
        pop.setAttribute('role', 'dialog');
        pop.setAttribute('aria-label', 'Why this? Memory provenance');
        pop.appendChild(el('div', 'zl-kicker', 'Why this now?'));
        if (!rows.length) {
          pop.appendChild(el('p', 'zl-pop-text', 'This reply is grounded in this chat and your learning memory. No extra personal facts were used.'));
          return;
        }
        pop.appendChild(el('p', 'zl-pop-text', 'What Zivo used to shape this reply:'));
        rows.slice(0, 12).forEach(function (r) {
          if (!r) return;
          var item = el('div', 'zl-prov');
          var kind = safeText(r.kind || r.source || 'memory', 40);
          item.appendChild(el('span', 'zl-prov-kind', kind));
          item.appendChild(el('b', 'zl-prov-label', safeText(r.label || r.title || r.kind || '', 120)));
          var detail = safeText(r.detail || r.value || r.text || '', 240);
          if (detail) item.appendChild(el('span', 'zl-prov-detail', detail));
          pop.appendChild(item);
        });
      }, { label: 'Why this? Memory provenance' });
    });
  }
  function openParkModal(row, lesson) {
    var q = lesson && lesson.objective ? safeText(lesson.objective, 200) : plain(rowText(row)).slice(0, 160);
    openConfirmNote({
      title: 'Park it for later', kicker: 'Parked questions',
      fields: [{ label: 'Question to park', value: q, placeholder: 'What do you want to come back to?' }],
      withWhy: true, okLabel: 'Park it',
      onOk: function (payload) {
        var question = (payload.values && payload.values[0]) || q;
        if (!question) { toast('Add the question you want to park.'); return; }
        api('park_add', { question: question, why: payload.why || '' }).then(function (d) {
          if (d && d.ok === false) { toast(errText(d, 'Could not park that yet.')); return; }
          toast('Parked for next time');
          refreshState();
        });
      }
    });
  }
  function selectedTextIn(row) {
    try {
      var sel = window.getSelection ? window.getSelection() : null;
      if (sel && !sel.isCollapsed) {
        var s = String(sel.toString() || '').trim();
        if (s) {
          var n = sel.anchorNode;
          var root = n && (n.nodeType === 1 ? n : n.parentNode);
          if (!row || !root || row === root || (row.contains && row.contains(root))) return s.slice(0, 500);
        }
      }
    } catch (e) {}
    var t = plain(rowText(row));
    return t.slice(0, 300);
  }
  function openMarginCompose(row) {
    var quote = selectedTextIn(row) || '(No text selected, so this uses the reply.)';
    openConfirmNote({
      title: 'Margin note', kicker: 'Quote and note', quote: quote,
      noteLabel: 'Your note', withWhy: false, okLabel: 'Save margin note',
      onOk: function (payload) {
        var note = (payload.note || '').trim();
        if (!note) { toast('Add a short note first.'); return; }
        api('margin_add', { quote: payload.quote, note: note }).then(function (d) {
          if (d && d.ok === false) { toast(errText(d, 'Could not save that note.')); return; }
          toast('Margin note saved');
          refreshState();
        });
      }
    });
  }
  function refreshMountedLessons() {
    try {
      var th = thread();
      if (!th) return;
      var rows = th.querySelectorAll('.msg.ai');
      for (var i = 0; i < rows.length; i++) {
        var row = rows[i];
        if (row.dataset.zlMounted !== '1') continue;
        var lesson = null;
        var mid = rowMessageId(row);
        var lessons = (state && state.lessons && typeof state.lessons === 'object') ? state.lessons : {};
        if (mid && lessons[String(mid)]) lesson = lessons[String(mid)];
        else if (row._zlOpts && row._zlOpts.lesson) lesson = row._zlOpts.lesson;
        else if (row._zlLesson) lesson = row._zlLesson;
        var key = lesson ? lessonKey(lesson) : 'none';
        if (row._zlRenderKey === key) continue;
        row._zlLesson = lesson;
        row._zlRenderKey = key;
        try { renderLessonForRow(row); } catch (e) {}
      }
    } catch (e) {}
  }
  function scanThread(force) {
    try {
      var th = thread();
      if (!th) return;
      var rows = th.querySelectorAll('.msg.ai');
      for (var i = 0; i < rows.length; i++) {
        var row = rows[i];
        if (row.dataset.zlMounted === '1') continue;
        if (!row.dataset.messageId && !(row._zlOpts && row._zlOpts.lesson)) {
          /* live rows mounted by wrapper set their flag; rows without ids are work placeholders */
          if (row.classList.contains('is-working')) continue;
        }
        mountReply(row, { history: true, messageId: row.dataset.messageId || undefined }, false);
      }
    } catch (e) {}
    if (force) refreshMountedLessons();
  }
  function mountReply(row, opts, isNew) {
    if (!row || !row.classList || !row.classList.contains('msg')) return;
    opts = (opts && typeof opts === 'object') ? opts : {};
    if (row.dataset.zlMounted === '1') {
      if (opts.lesson && !row._zlOpts) row._zlOpts = opts;
      return;
    }
    row.dataset.zlMounted = '1';
    row._zlOpts = opts;
    row._zlCompanion = opts.companion || row._zlCompanion || null;
    if (row._zlCompanion && row._zlCompanion.closing && row._zlCompanion.closing.self_assessment && row._zlCompanion.closing.self_assessment.status) {
      var srvSa = row._zlCompanion.closing.self_assessment;
      row._zlSelfAssess = { status: srvSa.status, title: srvSa.title || srvSa.topic || '', topic: srvSa.topic || '' };
    }
    var lesson = lessonFor(opts) || lessonForRow(row);
    if (lesson) row._zlLesson = lesson;
    var body = row.querySelector('.ai-body') || row;
    var wrap = el('div', 'zl-lesson-wrap');
    wrap.setAttribute('data-zl-lesson-wrap', '');
    // The lesson card (objective, activities, summary) is the closing panel of a reply:
    // keep it after the explanation, sources, study blocks, follow-ups and actions.
    body.appendChild(wrap);
    row._zlLessonWrap = wrap;
    row._zlRenderKey = lesson ? lessonKey(lesson) : 'none';
    try { renderLessonForRow(row); } catch (e) {}
    invokeReplyHandlers(row, opts);
  }
  function applyMarginHighlights() {
    try {
      var th = thread();
      if (!th) return;
      try {
        var old = th.querySelectorAll('mark.zl-hl');
        for (var oi = 0; oi < old.length; oi++) {
          var mk = old[oi];
          if (mk && mk.parentNode) mk.parentNode.replaceChild(document.createTextNode(mk.textContent || ''), mk);
        }
      } catch (e) {}
      var margins = Array.isArray(state.margins) ? state.margins : [];
      if (!margins.length) return;
      var quotes = [];
      margins.forEach(function (m) {
        var q = m && (m.quote || m.text);
        if (typeof q === 'string' && q.trim().length >= 12) quotes.push({ q: q.trim(), note: safeText(m.note || '', 200) });
      });
      if (!quotes.length) return;
      var changed = 0;
      var walker = document.createTreeWalker(th, NodeFilter.SHOW_TEXT, {
        acceptNode: function (node) {
          if (!node || !node.parentNode) return NodeFilter.FILTER_REJECT;
          var p = node.parentNode;
          if (p.closest && p.closest('.zl-hl,.zl-pop,.zl-modal,.katex,script,style,textarea')) return NodeFilter.FILTER_REJECT;
          if (node.nodeValue && node.nodeValue.trim().length >= 12) return NodeFilter.FILTER_ACCEPT;
          return NodeFilter.FILTER_REJECT;
        }
      });
      var nodes = [];
      var n;
      while ((n = walker.nextNode())) nodes.push(n);
      for (var qi = 0; qi < quotes.length && changed < 40; qi++) {
        var quote = quotes[qi].q;
        var quoteLower = quote.toLowerCase();
        for (var ni = 0; ni < nodes.length && changed < 40; ni++) {
          var node = nodes[ni];
          if (!node.parentNode || !node.nodeValue) continue;
          var idx = node.nodeValue.toLowerCase().indexOf(quoteLower);
          if (idx < 0) continue;
          try {
            var before = node.nodeValue.slice(0, idx);
            var match = node.nodeValue.slice(idx, idx + quote.length);
            var after = node.nodeValue.slice(idx + quote.length);
            var frag = document.createDocumentFragment();
            if (before) frag.appendChild(document.createTextNode(before));
            var mark = el('mark', 'zl-hl', match);
            if (quotes[qi].note) mark.title = quotes[qi].note;
            frag.appendChild(mark);
            if (after) frag.appendChild(document.createTextNode(after));
            node.parentNode.replaceChild(frag, node);
            nodes[ni] = null;
            changed += 1;
          } catch (e) {}
        }
      }
    } catch (e) {}
  }

  /* -- Inline lesson cards -------------------------------------------- */
  function localClozeCheck(answer, cloze) {
    function norm(s) {
      return String(s == null ? '' : s).toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
    }
    var a = norm(answer);
    var expected = cloze && cloze.answer ? String(cloze.answer) : '';
    var accepted = [expected].concat(asArray(cloze && cloze.accept)).map(norm).filter(Boolean);
    var ok = !!a && accepted.some(function (x) { return a === x || (x.length >= 4 && (a.indexOf(x) >= 0 || x.indexOf(a) >= 0)); });
    return { correct: ok, expected: expected, feedback: ok ? 'That fits.' : 'Not quite yet. Read the sentence again and try another wording.' };
  }
  function feedbackEl(result) {
    var ok = !!result.correct;
    var fb = el('p', 'zl-feedback ' + (ok ? 'is-ok' : 'is-bad'), safeText(result.feedback || (ok ? 'Correct.' : 'Not quite. Try again.'), 260));
    if (!ok && result.expected) fb.appendChild(el('span', 'zl-feedback-expected', ' Expected: ' + safeText(result.expected, 160)));
    return fb;
  }
  function renderInlineCards(host, row, lesson) {
    if (!host || !lesson || typeof lesson !== 'object') return;
    var mid = rowMessageId(row) || undefined;
    if (lesson.cloze && typeof lesson.cloze === 'object') mountCloze(host, row, lesson, mid);
    if (lesson.pretest && typeof lesson.pretest === 'object') mountGuessCard(host, row, lesson, 'pretest', lesson.pretest, mid);
    if (lesson.predict && typeof lesson.predict === 'object') mountGuessCard(host, row, lesson, 'predict', lesson.predict, mid);
    if (lesson.prereq && typeof lesson.prereq === 'object') mountPrereq(host, row, lesson, lesson.prereq, mid);
    if (lesson.teach_back && typeof lesson.teach_back === 'object') mountTeachBackCard(host, row, lesson, lesson.teach_back);
    if (lesson.defend && typeof lesson.defend === 'object') mountDefendCard(host, row, lesson, lesson.defend);
    if (lesson.flaw && typeof lesson.flaw === 'object') mountFlawCard(host, row, lesson, lesson.flaw, mid);
    if (lesson.mark && typeof lesson.mark === 'object') mountMarkCard(host, row, lesson, lesson.mark, mid);
    if (lesson.misconception && typeof lesson.misconception === 'object') mountMisconceptionCard(host, row, lesson, lesson.misconception, mid);
    if (lesson.transfer && typeof lesson.transfer === 'object') mountTransferCard(host, row, lesson, lesson.transfer, mid);
    if (lesson.remember && typeof lesson.remember === 'object') mountRememberCard(host, row, lesson, lesson.remember, mid);
    if (lesson.detour && typeof lesson.detour === 'object') mountDetourCard(host, row, lesson, lesson.detour, mid);
  }
  function mountCloze(host, row, lesson, mid) {
    var cloze = lesson.cloze;
    var c = el('div', 'zl-card zl-inline zl-cloze');
    c.appendChild(el('div', 'zl-kicker', 'Because-cloze'));
    var p = el('p', 'zl-cloze-line');
    p.appendChild(document.createTextNode(safeText(cloze.before || '', 240)));
    p.appendChild(document.createTextNode(' '));
    var inp = el('input', 'zl-inline-input');
    inp.type = 'text';
    inp.setAttribute('aria-label', 'Fill in the missing idea');
    inp.placeholder = '...';
    inp.autocomplete = 'off';
    p.appendChild(inp);
    if (cloze.after) p.appendChild(document.createTextNode(' ' + safeText(cloze.after, 240)));
    c.appendChild(p);
    var fbHost = el('div', 'zl-card-feedback');
    var checkBtn = btn('Check', 'zl-btn is-primary is-sm', function (ev, b) {
      var ans = inp.value.trim();
      if (!ans) { inp.focus(); return; }
      markBusy(b, true, 'Checking...');
      api('cloze_check', { message_id: mid, answer: ans, cloze: cloze }).then(function (d) {
        markBusy(b, false);
        var res = (d && d.result && typeof d.result === 'object') ? d.result : d;
        var result = (res && res.correct !== undefined) ? { correct: !!res.correct, expected: res.expected, feedback: res.feedback } : localClozeCheck(ans, cloze);
        fbHost.textContent = '';
        fbHost.appendChild(feedbackEl(result));
        if (result.correct) {
          inp.disabled = true;
          b.disabled = true;
          b.textContent = 'Done';
          c.classList.add('is-solved');
        }
        refreshState();
      });
    });
    c.appendChild(checkBtn);
    c.appendChild(fbHost);
    host.appendChild(c);
  }
  function mountGuessCard(host, row, lesson, kind, data, mid) {
    var options = asArray(data.options).map(function (o) { return safeText(o, 160); }).filter(Boolean).slice(0, 4);
    if (options.length < 2) return;
    var answerIdx = (data.answer !== undefined && data.answer !== null) ? toInt(data.answer, -1) : -1;
    var c = el('div', 'zl-card zl-inline zl-guess');
    c.appendChild(el('div', 'zl-kicker', kind === 'pretest' ? 'Quick pretest - guess first' : 'Predict first'));
    c.appendChild(el('p', 'zl-card-title', safeText(data.question || '', 240)));
    var list = el('div', 'zl-opt-list');
    var outcome = el('div', 'zl-outcome');
    var chosen = null;
    var opts = [];
    function reveal(guessIdx, res) {
      var isCorrect = (res && res.correct !== undefined) ? !!res.correct : (answerIdx >= 0 && guessIdx === answerIdx);
      var outcomeIdx = (res && res.answer !== undefined && res.answer !== null) ? toInt(res.answer, answerIdx) : answerIdx;
      var outcomeText = (outcomeIdx >= 0 && options[outcomeIdx]) ? options[outcomeIdx] : '';
      var why = (res && res.why) ? safeText(res.why, 240) : safeText(data.why || '', 240);
      opts.forEach(function (b, i) {
        b.disabled = true;
        b.classList.toggle('is-chosen', i === guessIdx);
        if (i === outcomeIdx) b.classList.add('is-correct');
        if (i === guessIdx && !isCorrect) b.classList.add('is-wrong');
      });
      outcome.textContent = '';
      var two = el('div', 'zl-two-col');
      var colA = el('div', 'zl-two-lane');
      colA.appendChild(el('span', 'zl-kicker', 'Your guess'));
      colA.appendChild(el('span', 'zl-lane-text', options[guessIdx] || ''));
      var colB = el('div', 'zl-two-lane is-model');
      colB.appendChild(el('span', 'zl-kicker', 'Outcome'));
      colB.appendChild(el('span', 'zl-lane-text', outcomeText || 'Recorded.'));
      two.appendChild(colA); two.appendChild(colB);
      outcome.appendChild(two);
      var badge = el('p', 'zl-feedback ' + (isCorrect ? 'is-ok' : 'is-bad'), isCorrect ? 'You predicted it.' : (outcomeIdx >= 0 ? 'Close. Lock that in and watch why.' : 'Guess locked in.'));
      outcome.appendChild(badge);
      if (why) outcome.appendChild(el('p', 'zl-card-text zl-why', why));
    }
    options.forEach(function (opt, i) {
      var letter = String.fromCharCode(65 + i);
      var b = btn(letter + '. ' + opt, 'zl-opt', function () {
        if (chosen !== null) return;
        chosen = i;
        opts.forEach(function (x) { x.disabled = true; });
        api('pretest_guess', { message_id: mid, guess: i, kind: kind, q_index: 0, options: options, answer: answerIdx >= 0 ? answerIdx : undefined }).then(function (d) {
          var res = (d && d.result && typeof d.result === 'object') ? d.result : d;
          reveal(i, res || {});
          refreshState();
        });
      });
      opts.push(b);
      list.appendChild(b);
    });
    c.appendChild(list);
    c.appendChild(outcome);
    host.appendChild(c);
  }
  function mountPrereq(host, row, lesson, prereq, mid) {
    var checks = asArray(prereq.checks).filter(function (ch) { return ch && Array.isArray(ch.options) && ch.options.length >= 2; }).slice(0, 4);
    if (!checks.length) return;
    var c = el('div', 'zl-card zl-inline zl-prereq');
    c.appendChild(el('div', 'zl-kicker', 'Before we start'));
    c.appendChild(el('p', 'zl-card-title', 'Bridge check'));
    var stateLocal = { done: 0, passed: 0, results: [] };
    var progress = el('div', 'zl-ready');
    var bar = el('div', 'zl-bar');
    var fill = el('div', 'zl-bar-fill');
    bar.appendChild(fill);
    var progText = el('span', 'zl-ready-text', 'Ready 0 of ' + checks.length);
    progress.appendChild(progText);
    progress.appendChild(bar);
    c.appendChild(progress);
    var missHost = el('div', 'zl-prereq-miss');
    var missShown = false;
    checks.forEach(function (ch, qi) {
      var block = el('div', 'zl-prereq-check');
      block.appendChild(el('p', 'zl-card-text', (qi + 1) + '. ' + safeText(ch.question || '', 220)));
      var list = el('div', 'zl-opt-list');
      var answerIdx = toInt(ch.answer, -1);
      var buttons = [];
      var locked = false;
      asArray(ch.options).slice(0, 4).forEach(function (opt, oi) {
        var b = btn(String.fromCharCode(65 + oi) + '. ' + safeText(opt, 160), 'zl-opt', function () {
          if (locked) return;
          locked = true;
          buttons.forEach(function (x) { x.disabled = true; });
          buttons[oi].classList.add('is-chosen');
          api('pretest_guess', { message_id: mid, guess: oi, kind: 'prereq', q_index: qi, options: ch.options, answer: answerIdx >= 0 ? answerIdx : undefined }).then(function (d) {
            var res = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
            var ok = (res.correct !== undefined) ? !!res.correct : (answerIdx >= 0 && oi === answerIdx);
            if (ok) {
              buttons[oi].classList.add('is-correct');
              stateLocal.passed += 1;
            } else {
              buttons[oi].classList.add('is-wrong');
              if (answerIdx >= 0 && buttons[answerIdx]) buttons[answerIdx].classList.add('is-correct');
              if (!missShown) {
                missShown = true;
                missHost.textContent = '';
                if (prereq.mini_lesson) missHost.appendChild(el('p', 'zl-card-text zl-mini-lesson', safeText(prereq.mini_lesson, 300)));
                var mrow = el('div', 'zl-actions-row');
                mrow.appendChild(btn('Try the retry question', 'zl-btn is-sm is-primary', function () {
                  ask(prereq.retry || ('Give me a fresh parallel question on: ' + (prereq.mini_lesson || 'this prerequisite')));
                }));
                missHost.appendChild(mrow);
              }
            }
            stateLocal.done += 1;
            var pct = Math.round((stateLocal.passed / checks.length) * 100);
            fill.style.width = pct + '%';
            progText.textContent = stateLocal.passed >= checks.length ? 'Ready' : ('Ready ' + stateLocal.passed + ' of ' + checks.length);
            progress.classList.toggle('is-ready', stateLocal.passed >= checks.length);
            refreshState();
          });
        });
        buttons.push(b);
        list.appendChild(b);
      });
      block.appendChild(list);
      c.appendChild(block);
    });
    c.appendChild(missHost);
    host.appendChild(c);
  }
  function mountTeachBackCard(host, row, lesson, tb) {
    var c = el('div', 'zl-card zl-inline zl-teachback-card');
    c.appendChild(el('div', 'zl-kicker', 'Teach-back role flip'));
    c.appendChild(el('p', 'zl-card-title', safeText(tb.prompt || 'Teach it back in one minute', 200)));
    var kp = asArray(tb.key_points).map(function (x) { return safeText(x, 100); }).filter(Boolean);
    if (kp.length) c.appendChild(el('p', 'zl-card-text zl-meta', kp.length + ' key ideas to hit. Zivo checks after you explain.'));
    c.appendChild(btn('Teach it back', 'zl-btn is-primary is-sm', function () {
      openTeachback('teachback', { row: row, lesson: lesson, messageId: rowMessageId(row) });
    }));
    host.appendChild(c);
  }
  function mountDefendCard(host, row, lesson, dfn) {
    var c = el('div', 'zl-card zl-inline zl-defend-card');
    c.appendChild(el('div', 'zl-kicker', 'Defend it'));
    c.appendChild(el('p', 'zl-card-title', safeText(dfn.challenge || 'What if your reasoning is pushed?', 220)));
    c.appendChild(btn('Defend it', 'zl-btn is-primary is-sm', function () {
      openTeachback('defend', { row: row, lesson: lesson, messageId: rowMessageId(row) });
    }));
    host.appendChild(c);
  }
  function flawLinesFrom(lesson, row) {
    if (lesson && lesson.flaw && Array.isArray(lesson.flaw.lines)) {
      return lesson.flaw.lines.map(function (l) { return safeText(l, 200); }).filter(Boolean).slice(0, 8);
    }
    var t = plain(rowText(row));
    var parts = splitSentences(t).map(function (s) { return safeText(s.trim(), 160); }).filter(Boolean);
    return parts.slice(0, 6);
  }
  function mountFlawCard(host, row, lesson, flaw, mid) {
    var lines = asArray(flaw.lines).map(function (l) { return safeText(l, 200); }).filter(Boolean).slice(0, 8);
    if (!lines.length) return;
    var c = el('div', 'zl-card zl-inline zl-flaw-card');
    c.appendChild(el('div', 'zl-kicker', 'Flaw finder'));
    c.appendChild(el('p', 'zl-card-title', safeText(flaw.title || 'Find the subtle flaw, if there is one', 200)));
    var selected = null;
    var lineBtns = [];
    var list = el('div', 'zl-opt-list');
    lines.forEach(function (line, i) {
      var b = btn((i + 1) + '. ' + line, 'zl-opt zl-flaw-line', function () {
        selected = i;
        lineBtns.forEach(function (x, xi) { x.classList.toggle('is-chosen', xi === i); x.setAttribute('aria-pressed', xi === i ? 'true' : 'false'); });
      }, { ariaLabel: 'Suspect line ' + (i + 1), ariaPressed: 'false' });
      lineBtns.push(b);
      list.appendChild(b);
    });
    var soundBtn = btn('No flaw - it is sound', 'zl-opt zl-flaw-line', function () {
      selected = -1;
      lineBtns.forEach(function (x) { x.classList.remove('is-chosen'); x.setAttribute('aria-pressed', 'false'); });
      soundBtn.classList.add('is-chosen');
    }, { ariaPressed: 'false' });
    lineBtns.push(soundBtn);
    list.appendChild(soundBtn);
    c.appendChild(list);
    var ta = el('textarea', 'zl-textarea');
    ta.rows = 2;
    ta.placeholder = 'Explain the flaw in one or two lines (or why it is sound)';
    ta.setAttribute('aria-label', 'Explain the flaw');
    c.appendChild(ta);
    var fbHost = el('div', 'zl-card-feedback');
    c.appendChild(btn('Submit verdict', 'zl-btn is-primary is-sm', function (ev, b) {
      if (selected === null) { toast('Pick a line first, or say it is sound.'); return; }
      markBusy(b, true, 'Checking...');
      var whyText = ta.value.trim() || (selected === -1 ? 'It looks sound to me.' : 'This line looks wrong.');
      api('teachback', { kind: 'flaw', message_id: mid, text: whyText, choice: selected, lesson: lesson }).then(function (d) {
        markBusy(b, false);
        var r = (d && d.result && typeof d.result === 'object') ? d.result : d;
        fbHost.textContent = '';
        if (!r || (r.ok === false) || !hasResultFields(r)) {
          fbHost.appendChild(el('p', 'zl-feedback is-bad', errText(d, 'Could not check that verdict right now.')));
          fbHost.appendChild(btn('Retry', 'zl-btn is-sm', function () { /* user can resubmit */ }));
          var rb = fbHost.querySelector('button'); if (rb) rb.addEventListener('click', function () { b.click(); });
          return;
        }
        fbHost.appendChild(renderResultBlock(r, { compact: true, kind: 'flaw' }));
        if (r.score !== undefined && Number(r.score) >= 70) c.classList.add('is-solved');
        refreshState();
      });
    }));
    c.appendChild(fbHost);
    host.appendChild(c);
  }
  function mountMarkCard(host, row, lesson, mark, mid) {
    var c = el('div', 'zl-card zl-inline zl-mark-card');
    c.appendChild(el('div', 'zl-kicker', 'Living mark scheme'));
    c.appendChild(el('p', 'zl-card-title', safeText(mark.prompt || 'Draft your answer. Zivo marks as you write.', 220)));
    var criteria = asArray(mark.criteria).map(function (x) { return safeText(x, 140); }).filter(Boolean).slice(0, 8);
    if (criteria.length) {
      var ul = el('ul', 'zl-criteria-list');
      criteria.forEach(function (cr) { ul.appendChild(el('li', '', cr)); });
      c.appendChild(ul);
    }
    var ta = el('textarea', 'zl-textarea');
    ta.rows = 3;
    ta.placeholder = 'Write your draft answer here...';
    ta.setAttribute('aria-label', 'Draft answer');
    c.appendChild(ta);
    var margin = el('p', 'zl-margin-note', 'Margin note: start writing and Zivo will flag criteria you have not mentioned yet.');
    function updateMargin() {
      if (!criteria.length) { margin.textContent = 'Margin note: Zivo will grade your draft against the mark scheme.'; return; }
      var text = ta.value.toLowerCase();
      var hit = 0, missing = [];
      criteria.forEach(function (cr) {
        var words = cr.toLowerCase().replace(/[^a-z0-9\s]/g, ' ').split(/\s+/).filter(function (w) { return w.length >= 4; });
        var found = words.length && words.some(function (w) { return text.indexOf(w) >= 0; });
        if (found) hit += 1; else missing.push(cr);
      });
      margin.textContent = 'Margin note: ' + hit + ' of ' + criteria.length + ' criteria mentioned' + (missing.length ? '. Missing: ' + missing.slice(0, 2).join('; ') : '.');
    }
    ta.addEventListener('input', updateMargin);
    c.appendChild(margin);
    var fbHost = el('div', 'zl-card-feedback');
    c.appendChild(btn('Grade now', 'zl-btn is-primary is-sm', function (ev, b) {
      var text = ta.value.trim();
      if (!text) { ta.focus(); return; }
      markBusy(b, true, 'Grading...');
      api('teachback', { kind: 'mark', message_id: mid, text: text, lesson: lesson }).then(function (d) {
        markBusy(b, false);
        var r = (d && d.result && typeof d.result === 'object') ? d.result : d;
        fbHost.textContent = '';
        if (!r || r.ok === false || !hasResultFields(r)) {
          fbHost.appendChild(el('p', 'zl-feedback is-bad', errText(d, 'Could not grade that draft right now.')));
          return;
        }
        fbHost.appendChild(renderResultBlock(r, { compact: true, kind: 'mark' }));
        refreshState();
      });
    }));
    c.appendChild(fbHost);
    host.appendChild(c);
  }
  function mountMisconceptionCard(host, row, lesson, mc, mid) {
    var c = el('div', 'zl-card zl-inline zl-misconception-card');
    c.appendChild(el('div', 'zl-kicker', 'Misconception microscope'));
    var two = el('div', 'zl-two-col');
    var colA = el('div', 'zl-two-lane');
    colA.appendChild(el('span', 'zl-kicker', 'Your rule'));
    colA.appendChild(el('span', 'zl-lane-text', safeText(mc.wrong || '', 220)));
    var colB = el('div', 'zl-two-lane is-model');
    colB.appendChild(el('span', 'zl-kicker', 'The model'));
    colB.appendChild(el('span', 'zl-lane-text', safeText(mc.right || '', 220)));
    two.appendChild(colA); two.appendChild(colB);
    c.appendChild(two);
    if (mc.probe) c.appendChild(el('p', 'zl-card-text zl-probe', safeText(mc.probe, 220)));
    var inp = el('input', 'zl-input');
    inp.type = 'text';
    inp.placeholder = mc.probe ? 'Answer the probe in your own words' : 'Say which rule fits better and why';
    inp.setAttribute('aria-label', 'Misconception probe answer');
    c.appendChild(inp);
    var fbHost = el('div', 'zl-card-feedback');
    c.appendChild(btn('Check my thinking', 'zl-btn is-primary is-sm', function (ev, b) {
      var ans = inp.value.trim();
      if (!ans) { inp.focus(); return; }
      markBusy(b, true, 'Checking...');
      api('microscope_answer', { answer: ans, probe: mc.probe || '', wrong: mc.wrong || '', right: mc.right || '', message_id: mid }).then(function (d) {
        markBusy(b, false);
        var r = (d && d.result && typeof d.result === 'object') ? d.result : d;
        fbHost.textContent = '';
        if (!d || d.ok === false) { fbHost.appendChild(el('p', 'zl-feedback is-bad', errText(d, 'Could not record that yet.'))); return; }
        var resolved = r.resolved !== undefined ? !!r.resolved : (d.resolved !== undefined ? !!d.resolved : false);
        var count = pickObj(r, ['ledger_count']) !== null ? pickObj(r, ['ledger_count']) : pickObj(d, ['ledger_count']);
        fbHost.appendChild(el('p', 'zl-feedback ' + (resolved ? 'is-ok' : 'is-bad'), resolved ? 'This misconception is now resolved.' : 'Thanks. This is now on your misconception ledger so Zivo can revisit it gently.' + (count !== null && count !== undefined ? ' (' + count + ' tracked)' : '')));
        if (resolved) c.classList.add('is-solved');
        refreshState();
      });
    }));
    c.appendChild(fbHost);
    host.appendChild(c);
  }
  function mountTransferCard(host, row, lesson, tr, mid) {
    var c = el('div', 'zl-card zl-inline zl-transfer-card');
    c.appendChild(el('div', 'zl-kicker', 'Same idea, new place'));
    c.appendChild(el('p', 'zl-card-title', safeText(tr.question || '', 240)));
    var ta = el('textarea', 'zl-textarea');
    ta.rows = 2;
    ta.placeholder = 'Try this new version first...';
    ta.setAttribute('aria-label', 'Transfer attempt');
    c.appendChild(ta);
    var revealHost = el('div', 'zl-card-feedback');
    var revealBtn = btn('Reveal and check', 'zl-btn is-primary is-sm', function (ev, b) {
      var attempt = ta.value.trim();
      if (!attempt) { ta.focus(); revealHost.textContent = ''; revealHost.appendChild(el('p', 'zl-form-status', 'Write a short attempt first, then reveal.')); return; }
      b.disabled = true;
      ta.disabled = true;
      revealHost.textContent = '';
      var ans = safeText(tr.answer || '', 260);
      var kp = asArray(tr.key_points).map(function (x) { return safeText(x, 120); }).filter(Boolean);
      if (ans) revealHost.appendChild(el('p', 'zl-card-text zl-answer-line', 'Answer: ' + ans));
      if (kp.length) {
        var ul = el('ul', 'zl-know-list');
        kp.forEach(function (k) { ul.appendChild(el('li', '', k)); });
        revealHost.appendChild(ul);
      }
      c.classList.add('is-solved');
      api('proof_award', {
        topic: safeText((state && state.spec && state.spec.subject) || (lesson && lesson.objective) || 'Transfer', 60),
        title: 'Transfer bridge: ' + safeText((tr.question || 'new context'), 60),
        quote: attempt.slice(0, 200)
      }).then(function () { refreshState(); });
    });
    c.appendChild(revealBtn);
    c.appendChild(revealHost);
    host.appendChild(c);
  }
  function localShortMatch(answer, expected, accept) {
    function norm(s) {
      return String(s == null ? '' : s).toLowerCase().replace(/[^a-z0-9\s]/g, ' ').replace(/\s+/g, ' ').trim();
    }
    var a = norm(answer);
    if (!a) return false;
    var list = [expected].concat(asArray(accept)).map(norm).filter(Boolean);
    return list.some(function (x) {
      if (a === x) return true;
      if (x.length >= 3 && (a.indexOf(x) >= 0 || x.indexOf(a) >= 0)) return true;
      var xs = x.split(' ').filter(function (w) { return w.length >= 3; });
      if (xs.length < 2) return false;
      var hits = xs.filter(function (w) { return a.indexOf(w) >= 0; }).length;
      return hits >= Math.max(2, Math.ceil(xs.length * 0.75));
    });
  }
  function mountRememberCard(host, row, lesson, rem, mid) {
    var c = el('div', 'zl-card zl-inline zl-remember-card');
    c.appendChild(el('div', 'zl-kicker', 'From Tuesday - quick recall'));
    c.appendChild(el('p', 'zl-card-title', safeText(rem.question || '', 220)));
    var inp = el('input', 'zl-input');
    inp.type = 'text';
    inp.placeholder = 'Answer from memory';
    inp.setAttribute('aria-label', 'Recall answer');
    c.appendChild(inp);
    var fbHost = el('div', 'zl-card-feedback');
    c.appendChild(btn('Check recall', 'zl-btn is-primary is-sm', function (ev, b) {
      var ans = inp.value.trim();
      if (!ans) { inp.focus(); return; }
      var localExpected = safeText(rem.answer || '', 200);
      var accept = asArray(rem.accept);
      var ok = localShortMatch(ans, localExpected, accept);
      fbHost.textContent = '';
      fbHost.appendChild(el('p', 'zl-feedback ' + (ok ? 'is-ok' : 'is-bad'), ok ? 'You remembered it.' : ('Not quite. Expected: ' + localExpected)));
      if (ok) { c.classList.add('is-solved'); inp.disabled = true; b.disabled = true; b.textContent = 'Recalled'; }
    }));
    c.appendChild(fbHost);
    host.appendChild(c);
  }
  function mountDetourCard(host, row, lesson, det, mid) {
    var c = el('div', 'zl-card zl-inline zl-detour');
    c.appendChild(el('div', 'zl-kicker', '90-second detour' + (det.topic ? ' - ' + safeText(det.topic, 60) : '')));
    c.appendChild(el('p', 'zl-card-title', safeText(det.question || '', 240)));
    var rowB = el('div', 'zl-actions-row');
    var answerBtn = btn('Answer', 'zl-btn is-primary is-sm', function () {
      rowB.textContent = '';
      rowB.appendChild(el('p', 'zl-form-status', 'Sent. We will come back to the main line right after.'));
      ask('90-second detour: ' + (det.question || '') + (det.topic ? ' (Topic: ' + det.topic + ')' : '') + '. Answer briefly, then bring me back to what we were doing.');
    });
    var deferBtn = btn('Defer', 'zl-btn is-sm', function () {
      rowB.textContent = '';
      rowB.appendChild(el('p', 'zl-form-status', 'Parked for later.'));
      api('park_add', { question: safeText(det.question || det.topic || 'Detour question', 220), why: 'Deferred 90-second detour' }).then(function () { refreshState(); });
    });
    rowB.appendChild(answerBtn);
    rowB.appendChild(deferBtn);
    c.appendChild(rowB);
    host.appendChild(c);
  }

  /* -- Teach-back modal and result renderer --------------------------- */
  function hasResultFields(r) {
    if (!r || typeof r !== 'object') return false;
    var keys = ['score', 'verdict', 'rows', 'covered', 'missed', 'gap', 'model', 'question', 'next', 'strengths', 'final', 'final_verdict', 'feedback', 'accepted', 'correct', 'streak', 'level', 'correct_answer', 'explanation', 'micro_reteach'];
    for (var i = 0; i < keys.length; i++) {
      var v = r[keys[i]];
      if (v !== undefined && v !== null && v !== '' && !(Array.isArray(v) && !v.length)) return true;
    }
    return false;
  }
  function scoreValue(v) {
    if (v === undefined || v === null) return null;
    if (typeof v === 'object') {
      if (v.pct !== undefined) return Number(v.pct);
      if (v.score !== undefined) return Number(v.score);
      if (v.value !== undefined) return Number(v.value);
      return null;
    }
    var n = Number(v);
    return isNaN(n) ? null : n;
  }
  function renderResultBlock(r, opts) {
    opts = opts || {};
    var core = (r.final && typeof r.final === 'object') ? Object.assign({}, r, r.final) : r;
    if (r.final_verdict && typeof r.final_verdict === 'object') core = Object.assign({}, core, r.final_verdict);
    var card = el('div', 'zl-result-card' + (opts.compact ? ' is-compact' : ''));
    var score = scoreValue(pickObj(core, ['score', 'pct', 'percent']));
    var verdict = safeText(pickObj(core, ['verdict', 'band', 'summary', 'label', 'feedback']) || '', 260);
    if (score !== null || verdict) {
      var head = el('div', 'zl-result-head');
      if (score !== null) head.appendChild(el('span', 'zl-result-score', String(Math.round(clamp(score, 0, 100))) + '/100'));
      if (verdict) head.appendChild(el('span', 'zl-result-verdict', verdict));
      card.appendChild(head);
    }
    if (core.feedback && String(core.feedback) !== verdict) {
      card.appendChild(el('p', 'zl-card-text zl-result-feedback', safeText(core.feedback, 300)));
    }
    var axes = [];
    if (core.accuracy !== undefined && core.accuracy !== null) axes.push(['Accuracy', core.accuracy]);
    if (core.depth !== undefined && core.depth !== null) axes.push(['Depth', core.depth]);
    if (core.responsiveness !== undefined && core.responsiveness !== null) axes.push(['Responsiveness', core.responsiveness]);
    if (axes.length) {
      var ax = el('div', 'zl-viva-axes');
      axes.forEach(function (pair) {
        var n = Number(pair[1]);
        ax.appendChild(el('span', 'zl-chip zl-chip-soft', pair[0] + ': ' + (isNaN(n) ? String(pair[1]) : Math.round(n) + '%')));
      });
      card.appendChild(ax);
    }
    var rows = asArray(core.rows);
    if (rows.length) {
      var ul = el('ul', 'zl-result-rows');
      rows.forEach(function (row) {
        if (!row) return;
        if (typeof row === 'string') { ul.appendChild(el('li', 'zl-result-row', row)); return; }
        var ok = row.ok !== undefined ? !!row.ok : (row.correct !== undefined ? !!row.correct : (row.status === 'ok' || row.status === 'pass' || row.pass === true));
        var li = el('li', 'zl-result-row ' + (ok ? 'is-ok' : 'is-gap'));
        li.appendChild(el('span', 'zl-row-badge', ok ? 'OK' : 'Gap'));
        li.appendChild(el('span', 'zl-row-label', safeText(row.label || row.name || row.title || '', 80)));
        var note = safeText(row.note || row.feedback || row.detail || '', 220);
        if (note) li.appendChild(el('span', 'zl-row-note', note));
        ul.appendChild(li);
      });
      card.appendChild(ul);
    }
    function listBlock(label, items, cls) {
      var arr = asArray(items).map(function (x) { return safeText(typeof x === 'string' ? x : (x && (x.label || x.text || x.name || x.word)) || '', 120); }).filter(Boolean);
      if (!arr.length) return;
      var block = el('div', 'zl-result-list ' + (cls || ''));
      block.appendChild(el('div', 'zl-label', label));
      var row = el('div', 'zl-chip-row');
      arr.forEach(function (x) { row.appendChild(el('span', 'zl-chip ' + (cls === 'is-ok' ? 'zl-chip-ok' : (cls === 'is-bad' ? 'zl-chip-bad' : 'zl-chip-soft')), x)); });
      block.appendChild(row);
      card.appendChild(block);
    }
    listBlock('Covered', core.covered, 'is-ok');
    listBlock('Missed', core.missed, 'is-bad');
    listBlock('What landed', core.strengths, '');
    var gap = pickObj(core, ['gap']);
    if (gap) {
      var gapText = typeof gap === 'object' ? safeText(gap.label || gap.text || gap.detail || '', 260) : safeText(gap, 260);
      if (gapText) {
        var gb = el('div', 'zl-gap-box');
        gb.appendChild(el('b', '', 'One gap to close'));
        gb.appendChild(el('span', '', gapText));
        card.appendChild(gb);
      }
    }
    if (core.explanation) {
      var ex = el('p', 'zl-card-text zl-mini-lesson', safeText(core.explanation, 320));
      card.appendChild(ex);
    }
    if (core.micro_reteach) {
      var mr = el('div', 'zl-gap-box');
      mr.appendChild(el('b', '', '20-second micro-reteach'));
      mr.appendChild(el('span', '', safeText(core.micro_reteach, 300)));
      card.appendChild(mr);
    }
    if (core.correct_answer) card.appendChild(el('p', 'zl-card-text zl-answer-line', 'Answer: ' + safeText(core.correct_answer, 240)));
    var model = pickObj(core, ['model', 'model_answer', 'sample']);
    if (model) {
      var mb = el('div', 'zl-model-box');
      mb.appendChild(el('b', '', 'Model answer'));
      mb.appendChild(el('span', '', safeText(model, 420)));
      card.appendChild(mb);
    }
    var q = pickObj(core, ['question', 'next_question']);
    var nxt = pickObj(core, ['next']);
    var nextBits = [];
    if (q) nextBits.push(safeText(q, 260));
    if (nxt && String(nxt) !== String(q)) nextBits.push(safeText(nxt, 260));
    if (nextBits.length) {
      var nb = el('div', 'zl-next-box');
      nb.appendChild(el('b', '', q ? 'Next question' : 'Next'));
      nextBits.forEach(function (t) { nb.appendChild(el('span', 'zl-next-text', t)); });
      card.appendChild(nb);
      card._zlNextText = nextBits.join(' ');
    }
    return card;
  }
  function teachbackConfig(kind, ctx) {
    var lesson = ctx.lesson || null;
    var cfg = {
      kind: kind, title: 'Teach it back', kicker: 'Teach-back role flip',
      prompt: '', placeholder: 'Explain it in your own words, simply and completely.',
      submitLabel: 'Check my explanation', criteria: []
    };
    var tb = lesson && lesson.teach_back && typeof lesson.teach_back === 'object' ? lesson.teach_back : null;
    var fn = lesson && lesson.feynman && typeof lesson.feynman === 'object' ? lesson.feynman : null;
    var dfn = lesson && lesson.defend && typeof lesson.defend === 'object' ? lesson.defend : null;
    var vv = lesson && lesson.viva && typeof lesson.viva === 'object' ? lesson.viva : null;
    var fl = lesson && lesson.flaw && typeof lesson.flaw === 'object' ? lesson.flaw : null;
    var mk = lesson && lesson.mark && typeof lesson.mark === 'object' ? lesson.mark : null;
    if (kind === 'teachback') {
      cfg.kicker = 'Teach-back role flip';
      cfg.prompt = (tb && tb.prompt) || 'Explain it in your own words, simply and completely.';
      cfg.placeholder = 'Explain it like I am learning it for the first time...';
    } else if (kind === 'feynman') {
      cfg.title = 'Explain it simply'; cfg.kicker = 'Explain it to a curious 12-year-old';
      cfg.prompt = (fn && fn.prompt) || (tb && tb.prompt) || 'Explain this simply enough for a curious 12-year-old.';
      cfg.placeholder = 'Use short words and one everyday example...';
    } else if (kind === 'defend') {
      cfg.title = 'Defend it'; cfg.kicker = 'Claim, challenge, revised claim';
      cfg.prompt = (dfn && dfn.challenge) || 'What if someone challenges your answer? Defend your reasoning.';
      cfg.placeholder = 'Give your reasoning, then answer the what-if challenge...';
      cfg.submitLabel = 'Submit defense';
    } else if (kind === 'viva') {
      cfg.title = 'Viva room'; cfg.kicker = 'A polite skeptic asks up to 3 questions';
      cfg.prompt = (vv && vv.topic) ? ('Topic: ' + vv.topic) : 'Defend your understanding in a short viva.';
      cfg.placeholder = 'Answer the question out loud or type it...';
      cfg.submitLabel = 'Answer';
    } else if (kind === 'flaw') {
      cfg.title = 'Flaw finder'; cfg.kicker = 'Find the subtle error, or say it is sound';
      cfg.prompt = (fl && fl.title) || 'Read each line. Is one flawed? Pick it and explain why.';
      cfg.placeholder = 'Explain the flaw in one or two lines, or why the reasoning is sound...';
      cfg.submitLabel = 'Submit verdict';
    } else if (kind === 'mark') {
      cfg.title = 'Living mark scheme'; cfg.kicker = 'Draft, margin notes, then grade';
      cfg.prompt = (mk && mk.prompt) || 'Draft your answer. Zivo gives margin notes and partial marks.';
      cfg.placeholder = 'Write or dictate your draft answer here...';
      cfg.submitLabel = 'Grade now';
      cfg.criteria = asArray(mk && mk.criteria).concat(!mk || !asArray(mk && mk.criteria).length ? asArray(tb && tb.key_points) : []).concat(!mk && !tb && asArray(lesson && lesson.key_points)).map(function (x) { return safeText(x, 140); }).filter(Boolean).slice(0, 8);
    }
    return cfg;
  }
  function postcardDateLabel(at) {
    try {
      var d = new Date(typeof at === 'number' ? at : (at ? Date.parse(at) : Date.now()));
      if (isNaN(d.getTime())) return '';
      return d.toISOString().slice(0, 10);
    } catch (e) { return ''; }
  }
  function utf8ToB64(s) {
    try { return btoa(unescape(encodeURIComponent(String(s)))); } catch (e) { return ''; }
  }
  function b64ToUtf8(s) {
    try { return decodeURIComponent(escape(atob(String(s)))); } catch (e) { return ''; }
  }
  function b64urlEncodeJson(obj) {
    try { return utf8ToB64(JSON.stringify(obj)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); } catch (e) { return ''; }
  }
  function b64urlDecodeJson(s) {
    try {
      var x = String(s || '').replace(/-/g, '+').replace(/_/g, '/');
      while (x.length % 4) x += '=';
      var raw = b64ToUtf8(x);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return (parsed && typeof parsed === 'object') ? parsed : null;
    } catch (e) { return null; }
  }
  function buildPostcardLink(d, text) {
    d = (d && typeof d === 'object') ? d : {};
    var link = d.link || (d.postcard && d.postcard.link) || '';
    if (typeof link === 'string' && link.trim()) {
      var s = link.trim();
      if (/^https?:\/\//i.test(s)) return s;
      if (s.charAt(0) === '#') return location.origin + location.pathname + location.search + s;
      if (s.charAt(0) === '/') return location.origin + s;
      return location.origin + location.pathname + location.search + '#zl-postcard=' + encodeURIComponent(s);
    }
    var payload = (d.payload && typeof d.payload === 'object') ? d.payload : { v: 'zlpostcard1', text: safeText(text, 600), at: Date.now() };
    var enc = b64urlEncodeJson(payload);
    if (!enc) return '';
    return location.origin + location.pathname + location.search + '#zl-postcard=' + enc;
  }
  function openPostcardModal(row, lesson) {
    closePopover();
    var init = lesson && lesson.objective ? safeText(lesson.objective, 300) : plain(rowText(row)).slice(0, 400);
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Make a short teach-back postcard to send to a friend. They get your idea and one question to try in Zivo.'));
    var ta = el('textarea', 'zl-textarea');
    ta.rows = 4;
    ta.value = init;
    ta.placeholder = 'One idea you can now explain in your own words...';
    ta.setAttribute('aria-label', 'Postcard text');
    wrap.appendChild(ta);
    var status = el('p', 'zl-form-status', '');
    var out = el('div', 'zl-postcard-out');
    var rowEl = el('div', 'zl-actions-row');
    rowEl.appendChild(btn('Make postcard', 'zl-btn is-primary', function (ev, b) {
      var text = ta.value.trim();
      if (!text) { ta.focus(); return; }
      markBusy(b, true, 'Making...');
      api('postcard', { text: text.slice(0, 600), source: 'chat' }).then(function (d) {
        markBusy(b, false);
        if (d && d.ok === false && !d.link && !d.payload) { status.textContent = errText(d, 'Could not make that postcard right now.'); return; }
        var link = buildPostcardLink(d, text);
        out.textContent = '';
        if (!link) { status.textContent = 'Could not build a share link. Try again.'; return; }
        status.textContent = 'Postcard ready. Copy the link and send it to a friend.';
        var preview = el('div', 'zl-postcard-view is-preview');
        preview.appendChild(el('div', 'zl-kicker', 'Teach-back postcard'));
        preview.appendChild(el('p', 'zl-postcard-text', text));
        out.appendChild(preview);
        var lr = el('div', 'zl-link-row');
        var inp = el('input', 'zl-input');
        inp.type = 'text';
        inp.readOnly = true;
        inp.value = link;
        inp.setAttribute('aria-label', 'Postcard link');
        lr.appendChild(inp);
        lr.appendChild(btn('Copy link', 'zl-btn is-sm', function () { copyText(link); }));
        out.appendChild(lr);
        toast('Postcard saved');
        refreshState();
      });
    }));
    rowEl.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(rowEl);
    wrap.appendChild(status);
    wrap.appendChild(out);
    var ctx = openModal({ title: 'Teach-back postcard', kicker: 'Send a friend one idea', body: wrap });
  }
  function openPostcardFromHash(enc) {
    var payload = b64urlDecodeJson(enc);
    var text = payload && typeof payload.text === 'string' ? safeText(payload.text, 600) : '';
    var dateLabel = payload && payload.at ? postcardDateLabel(payload.at) : '';
    var wrap = el('div', 'zl-postcard-view');
    wrap.appendChild(el('div', 'zl-kicker', 'Teach-back postcard'));
    if (text) {
      wrap.appendChild(el('p', 'zl-postcard-text', text));
      if (dateLabel) wrap.appendChild(el('p', 'zl-session-meta', 'Sent ' + dateLabel));
    } else {
      wrap.appendChild(el('p', 'zl-card-text', 'This postcard link could not be read, but you can still try the idea in Zivo.'));
    }
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Try this in Zivo', 'zl-btn is-primary', function () {
      ctx.close();
      if (text) ask('I received a teach-back postcard about this idea: "' + text.slice(0, 180) + '". Teach it to me and check my understanding with one question.');
      else ask('I received a teach-back postcard. Teach me one interesting idea and check my understanding.');
    }));
    row.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(row);
    var ctx = openModal({ title: 'A friend sent you a postcard', kicker: 'Try this in Zivo', body: wrap });
  }
  function openTeachback(kind, ctx) {
    closePopover();
    if (['teachback', 'feynman', 'defend', 'viva', 'flaw', 'mark'].indexOf(kind) < 0) kind = 'teachback';
    ctx = (ctx && typeof ctx === 'object') ? ctx : {};
    ctx.kind = kind;
    ctx.lesson = ctx.lesson || lessonForRow(ctx.row) || null;
    ctx.messageId = ctx.messageId || rowMessageId(ctx.row) || '';
    var cfg = teachbackConfig(kind, ctx);
    var wrap = el('div', 'zl-tb');
    if (cfg.prompt) wrap.appendChild(el('p', 'zl-tb-prompt', cfg.prompt));

    var choice = null;
    var choiceBtns = [];
    if (kind === 'flaw') {
      var lines = flawLinesFrom(ctx.lesson, ctx.row);
      if (!lines.length) {
        choice = -1;
        wrap.appendChild(el('p', 'zl-form-status', 'No worked lines came with this reply. Describe the reasoning you want checked below, or submit "no flaw".'));
      }
      if (lines.length) {
        var lblock = el('div', 'zl-opt-list');
        lines.forEach(function (line, i) {
          var b = btn((i + 1) + '. ' + line, 'zl-opt zl-flaw-line', function () {
            choice = i;
            choiceBtns.forEach(function (x, xi) { x.classList.toggle('is-chosen', xi === i); x.setAttribute('aria-pressed', xi === i ? 'true' : 'false'); });
          }, { ariaLabel: 'Suspect line ' + (i + 1), ariaPressed: 'false' });
          choiceBtns.push(b);
          lblock.appendChild(b);
        });
        var soundBtn = btn('No flaw - it is sound', 'zl-opt zl-flaw-line', function () {
          choice = -1;
          choiceBtns.forEach(function (x) { x.classList.remove('is-chosen'); x.setAttribute('aria-pressed', 'false'); });
          soundBtn.classList.add('is-chosen');
          soundBtn.setAttribute('aria-pressed', 'true');
        }, { ariaPressed: 'false' });
        choiceBtns.push(soundBtn);
        lblock.appendChild(soundBtn);
        wrap.appendChild(lblock);
      }
    }
    if (kind === 'mark' && cfg.criteria.length) {
      var cul = el('ul', 'zl-criteria-list');
      cfg.criteria.forEach(function (cr) { cul.appendChild(el('li', '', cr)); });
      wrap.appendChild(cul);
    }
    var vivaLog = null, vivaQ = null;
    if (kind === 'viva') {
      vivaLog = el('div', 'zl-viva-log');
      vivaLog.setAttribute('aria-live', 'polite');
      wrap.appendChild(vivaLog);
      vivaQ = el('p', 'zl-tb-question', '');
      wrap.appendChild(vivaQ);
    }
    var marginEl = null;
    if (kind === 'mark') {
      marginEl = el('p', 'zl-margin-note', 'Margin note: start writing and Zivo will flag criteria you have not mentioned yet.');
      wrap.appendChild(marginEl);
    }
    var ta = el('textarea', 'zl-textarea zl-tb-input');
    ta.rows = kind === 'mark' ? 5 : 4;
    ta.placeholder = cfg.placeholder;
    ta.setAttribute('aria-label', cfg.title + ' answer');
    wrap.appendChild(ta);
    var tools = el('div', 'zl-tb-tools');
    var countEl = el('span', 'zl-tb-count', '0 words');
    function wordCount() {
      var n = ta.value.trim() ? ta.value.trim().split(/\s+/).length : 0;
      countEl.textContent = n + (n === 1 ? ' word' : ' words');
    }
    function updateMarkMargin() {
      if (!marginEl) return;
      if (!cfg.criteria.length) { marginEl.textContent = 'Margin note: Zivo will grade your draft against the mark scheme.'; return; }
      var text = ta.value.toLowerCase();
      var hit = 0, missing = [];
      cfg.criteria.forEach(function (cr) {
        var words = cr.toLowerCase().replace(/[^a-z0-9\s]/g, ' ').split(/\s+/).filter(function (w) { return w.length >= 4; });
        var found = words.length && words.some(function (w) { return text.indexOf(w) >= 0; });
        if (found) hit += 1; else missing.push(cr);
      });
      marginEl.textContent = 'Margin note: ' + hit + ' of ' + cfg.criteria.length + ' criteria mentioned' + (missing.length ? '. Missing: ' + missing.slice(0, 2).join('; ') : '.');
    }
    var micBtn = null, recHandle = null, micOn = false, micBase = '';
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SR) {
      micBtn = btn('Speak', 'zl-btn is-sm zl-mic-btn', function () {
        if (micOn) {
          micOn = false;
          if (recHandle) { try { recHandle.stop(); } catch (e) {} }
          micBtn.textContent = 'Speak'; micBtn.classList.remove('is-live'); micBtn.setAttribute('aria-pressed', 'false');
          updateMarkMargin();
          return;
        }
        micBase = ta.value ? ta.value.trim() + ' ' : '';
        micOn = true;
        micBtn.textContent = 'Stop mic'; micBtn.classList.add('is-live'); micBtn.setAttribute('aria-pressed', 'true');
        recHandle = recordSpeech({
          lang: 'en-US',
          onInterim: function (t) { ta.value = micBase + t; wordCount(); updateMarkMargin(); },
          onText: function (t) { ta.value = micBase + t; wordCount(); updateMarkMargin(); },
          onDone: function (t) { if (t) { ta.value = micBase + t; wordCount(); updateMarkMargin(); } micOn = false; micBtn.textContent = 'Speak'; micBtn.classList.remove('is-live'); micBtn.setAttribute('aria-pressed', 'false'); },
          onError: function () { micOn = false; micBtn.textContent = 'Speak'; micBtn.classList.remove('is-live'); toast('Mic did not work. Type instead.'); }
        });
        if (!recHandle || !recHandle.supported) { micOn = false; micBtn.textContent = 'Speak'; micBtn.classList.remove('is-live'); toast('Voice typing is not available here. Type instead.'); }
      }, { ariaLabel: 'Speak your answer', ariaPressed: 'false' });
      tools.appendChild(micBtn);
    }
    tools.appendChild(countEl);
    wrap.appendChild(tools);
    ta.addEventListener('input', function () { wordCount(); updateMarkMargin(); });
    var patchHint = el('p', 'zl-tb-patch-hint', '');
    patchHint.hidden = true;
    wrap.appendChild(patchHint);
    var submitRow = el('div', 'zl-actions-row');
    var submitLabelDefault = cfg.submitLabel;
    var submitBtn = btn(submitLabelDefault, 'zl-btn is-primary', function (ev, b) { submit(); });
    submitRow.appendChild(submitBtn);
    submitRow.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(submitRow);
    var resultHost = el('div', 'zl-tb-result-host');
    resultHost.setAttribute('aria-live', 'polite');
    wrap.appendChild(resultHost);
    var extraHost = el('div', 'zl-tb-extra');
    wrap.appendChild(extraHost);
    var modal = openModal({ title: cfg.title, kicker: cfg.kicker, body: wrap, wide: kind === 'mark' || kind === 'viva' || kind === 'flaw' });
    var busy = false;
    var vivaCount = 0;
    var vivaFinal = false;

    function appendVivaLine(speaker, text) {
      if (!vivaLog) return;
      var line = el('div', 'zl-viva-line is-' + speaker);
      line.appendChild(el('span', 'zl-kicker', speaker === 'you' ? 'You' : 'Skeptic'));
      line.appendChild(el('span', 'zl-viva-text', safeText(text, 400)));
      vivaLog.appendChild(line);
    }
    function setVivaQuestion(q) {
      if (!vivaQ) return;
      var text = safeText(q || '', 300);
      vivaQ.textContent = text;
      vivaQ.hidden = !text;
    }
    function finishViva() {
      vivaFinal = true;
      ta.disabled = true;
      submitBtn.disabled = true;
      submitBtn.textContent = 'Viva complete';
      if (micBtn) micBtn.disabled = true;
    }
    if (kind === 'viva') {
      var openers = asArray(ctx.lesson && ctx.lesson.viva && ctx.lesson.viva.openers).map(function (x) { return safeText(x, 200); }).filter(Boolean);
      setVivaQuestion(openers[0] || 'Convince me that you understand this idea.');
      api('viva_start', { message_id: ctx.messageId || undefined, lesson: ctx.lesson || undefined }).then(function (d) {
        var r = (d && d.result && typeof d.result === 'object') ? d.result : d;
        var q = r && (r.question || r.opener || r.prompt);
        if (q) setVivaQuestion(q);
      });
    }

    function showPostcardResult(text, source) {
      extraHost.textContent = '';
      var box = el('div', 'zl-postcard-out');
      var status = el('p', 'zl-form-status', 'Making postcard...');
      box.appendChild(status);
      extraHost.appendChild(box);
      api('postcard', { text: safeText(text, 600), source: source || kind }).then(function (d) {
        status.remove();
        if (d && d.ok === false && !d.link && !d.payload) {
          box.appendChild(el('p', 'zl-form-status', errText(d, 'Could not make that postcard right now.')));
          return;
        }
        var link = buildPostcardLink(d, text);
        if (!link) { box.appendChild(el('p', 'zl-form-status', 'Could not build a share link.')); return; }
        box.appendChild(el('p', 'zl-form-status', 'Postcard ready. Copy the link and send it to a friend.'));
        var lr = el('div', 'zl-link-row');
        var inp = el('input', 'zl-input');
        inp.type = 'text'; inp.readOnly = true; inp.value = link;
        inp.setAttribute('aria-label', 'Postcard link');
        lr.appendChild(inp);
        lr.appendChild(btn('Copy link', 'zl-btn is-sm', function () { copyText(link); }));
        box.appendChild(lr);
        toast('Postcard saved');
        refreshState();
      });
    }
    function renderFeedback(r, d, cfgLocal) {
      resultHost.textContent = '';
      extraHost.textContent = '';
      var card = renderResultBlock(r, { kind: kind });
      resultHost.appendChild(card);
      var proofSaved = null;
      if (d && d.proof_awarded) {
        var proofObj = (d && d.proof && typeof d.proof === 'object') ? d.proof : {};
        if (!proofObj.quote) proofObj.quote = (ctx.lastText || r.model || '').slice(0, 180);
        if (!proofObj.date) {
          try { proofObj.date = new Date().toISOString().slice(0, 10); } catch (e) { proofObj.date = ''; }
        }
        if (proofObj.quote) {
          proofSaved = proofObj;
          var proofBox = el('div', 'zl-proof-saved');
          proofBox.appendChild(el('div', 'zl-closing-label', 'In your words'));
          var pq = el('blockquote', 'zl-in-your-words', '\u201c' + safeText(proofObj.quote, 180) + '\u201d');
          pq.setAttribute('aria-label', 'Your explanation, saved to proofs');
          proofBox.appendChild(pq);
          proofBox.appendChild(el('div', 'zl-in-your-words-rule'));
          proofBox.appendChild(el('span', 'zl-proof-stamp', 'Proved' + (proofObj.date ? ' \u00b7 ' + safeText(proofObj.date, 20) : '')));
          resultHost.appendChild(proofBox);
          try { if (window.ZivoCompanion && typeof ZivoCompanion.onProof === 'function') ZivoCompanion.onProof(proofObj, ctx, ctx.row); } catch (e) {}
        }
      }
      var extras = el('div', 'zl-actions-row zl-tb-followups');
      if (proofSaved) {
        extras.appendChild(btn('Keep this in my notebook', 'zl-btn is-primary', function (ev, b) {
          if (b) { b.disabled = true; b.textContent = 'Kept in your notebook'; }
          toast('Saved in What I remember');
          try { if (modal && modal.close) modal.close(); } catch (e) {}
        }));
      }
      if (card._zlNextText) {
        extras.appendChild(btn('Send next question', 'zl-btn is-sm', function () {
          modal.close();
          ask(card._zlNextText);
        }));
      }
      if (r.gap) {
        var gapText = typeof r.gap === 'object' ? safeText(r.gap.label || r.gap.text || r.gap.detail || '', 260) : safeText(r.gap, 260);
        extras.appendChild(btn('Patch the gap', 'zl-btn is-sm', function () {
          extraHost.textContent = '';
          resultHost.appendChild(extras);
          patchHint.hidden = false;
          patchHint.textContent = 'Patch the gap: ' + gapText + ' Try again below.';
          ta.disabled = false;
          submitBtn.disabled = false;
          submitBtn.textContent = 'Retry with patch';
          ta.value = '';
          wordCount(); updateMarkMargin();
          try { ta.focus(); } catch (e) {}
        }));
      }
      extras.appendChild(btn('Send a postcard', 'zl-btn is-sm zl-link-btn', function () {
        var text = (ctx.lastText || r.model || cfg.prompt || 'One idea I can now explain.').trim();
        showPostcardResult(text, cfgLocal.kind);
      }));
      extraHost.appendChild(extras);
      try {
        if (d && d.learning_path && typeof window.updateActiveLearningPath === 'function') {
          window.updateActiveLearningPath(d.learning_path, null, { sid: (typeof sid === 'function' ? sid() : '') });
        }
        if (window.ZivoCompanion && typeof ZivoCompanion.refresh === 'function') ZivoCompanion.refresh();
      } catch (e) {}
    }
    function submit() {
      if (busy) return;
      if (kind === 'viva' && vivaFinal) return;
      var text = ta.value.trim();
      if (kind === 'flaw') {
        if (choice === null) { toast('Pick the line you suspect first, or say it is sound.'); return; }
        if (!text) text = choice === -1 ? 'It looks sound to me.' : 'This line looks wrong.';
      } else if (!text) {
        try { ta.focus(); } catch (e) {}
        return;
      }
      busy = true;
      markBusy(submitBtn, true, kind === 'mark' ? 'Grading...' : (kind === 'viva' ? 'Sending...' : 'Checking...'));
      if (micOn && micBtn) { micOn = false; if (recHandle) { try { recHandle.stop(); } catch (e) {} } micBtn.textContent = 'Speak'; micBtn.classList.remove('is-live'); }
      if (kind === 'viva') {
        appendVivaLine('you', text);
        ctx.lastText = text;
        api('viva_answer', { text: text, message_id: ctx.messageId || undefined, lesson: ctx.lesson || undefined }).then(function (d) {
          busy = false;
          markBusy(submitBtn, false);
          if (!d || d.ok === false) {
            resultHost.textContent = '';
            resultHost.appendChild(el('p', 'zl-feedback is-bad', errText(d, 'Could not send that answer right now.')));
            return;
          }
          var r = (d.result && typeof d.result === 'object') ? d.result : d;
          var nextQ = r.question || r.next_question || (typeof r.next === 'string' && /\?/.test(r.next) ? r.next : '');
          var finalObj = r.final && typeof r.final === 'object' ? r.final : (r.final_verdict && typeof r.final_verdict === 'object' ? r.final_verdict : null);
          var isFinal = !!(r.final || r.final_verdict || r.done || r.verdict && (!nextQ || vivaCount >= 2));
          if (hasResultFields(r) && (isFinal || r.rows || r.score !== undefined)) renderFeedback(r, d, cfg);
          else { resultHost.textContent = ''; extraHost.textContent = ''; }
          vivaCount += 1;
          if (nextQ && !r.final && !(r.done)) {
            appendVivaLine('coach', nextQ);
            setVivaQuestion(nextQ);
            ta.value = '';
            wordCount();
            submitBtn.textContent = 'Answer';
            try { ta.focus(); } catch (e) {}
            if (vivaCount >= 3) {
              /* allow the current question; final verdict arrives when server says so */
            }
          } else {
            if (finalObj && !hasResultFields(r)) {
              resultHost.textContent = '';
              resultHost.appendChild(renderResultBlock(finalObj, { kind: 'viva' }));
            }
            finishViva();
          }
          refreshState();
        }, function () { busy = false; markBusy(submitBtn, false); });
        return;
      }
      ctx.lastText = text;
      var payload = { kind: kind, text: text, message_id: ctx.messageId || undefined, lesson: ctx.lesson || undefined };
      if (kind === 'flaw') payload.choice = choice;
      if (kind === 'defend' && ctx.lesson && ctx.lesson.defend) payload.challenge = ctx.lesson.defend.challenge;
      if (kind === 'mark' && cfg.criteria.length) payload.criteria = cfg.criteria;
      api('teachback', payload).then(function (d) {
        busy = false;
        markBusy(submitBtn, false);
        if (submitBtn.textContent === submitLabelDefault) submitBtn.textContent = 'Check again';
        resultHost.textContent = '';
        extraHost.textContent = '';
        if (!d || d.ok === false) {
          resultHost.appendChild(el('p', 'zl-feedback is-bad', errText(d, 'Could not reach the coach right now.')));
          var retryRow = el('div', 'zl-actions-row');
          retryRow.appendChild(btn('Retry', 'zl-btn is-sm', function () { submit(); }));
          resultHost.appendChild(retryRow);
          return;
        }
        var r = (d.result && typeof d.result === 'object') ? d.result : d;
        if (!hasResultFields(r)) {
          resultHost.appendChild(el('p', 'zl-feedback is-bad', 'No feedback came back yet. Your words were kept, so you can retry.'));
          var rr = el('div', 'zl-actions-row');
          rr.appendChild(btn('Retry', 'zl-btn is-sm', function () { submit(); }));
          resultHost.appendChild(rr);
          return;
        }
        renderFeedback(r, d, cfg);
        refreshState();
      }, function () {
        busy = false;
        markBusy(submitBtn, false);
        resultHost.textContent = '';
        resultHost.appendChild(el('p', 'zl-feedback is-bad', 'Connection lost before feedback arrived. Try again.'));
      });
    }
    wordCount();
    return modal;
  }

  /* -- Ledger and list normalization ---------------------------------- */
  function normList(v) {
    if (Array.isArray(v)) return v;
    if (v && typeof v === 'object') {
      if (Array.isArray(v.items)) return v.items;
      if (Array.isArray(v.entries)) return v.entries;
      if (Array.isArray(v.list)) return v.list;
      if (Array.isArray(v.results)) return v.results;
      return Object.keys(v).map(function (k) {
        var x = v[k];
        if (x && typeof x === 'object') return x;
        return { label: k, text: String(x == null ? '' : x) };
      });
    }
    return [];
  }
  function listLabels(v, max) {
    return normList(v).map(function (x) {
      if (typeof x === 'string') return safeText(x, 140);
      if (!x || typeof x !== 'object') return '';
      return safeText(x.label || x.text || x.title || x.topic || x.wrong || x.word || x.phrase || x.question || '', 140);
    }).filter(Boolean).slice(0, max || 12);
  }

  /* -- Mindscape map modal -------------------------------------------- */
  function synthSpine() {
    var nodes = [], edges = [];
    var lessons = (state && state.lessons && typeof state.lessons === 'object') ? state.lessons : {};
    Object.keys(lessons).slice(-12).forEach(function (mid) {
      var l = lessons[mid];
      if (l && l.objective) nodes.push({ id: 'lesson:' + mid, label: safeText(l.objective, 100), status: 'new', topic: 'From this chat' });
    });
    var mis = normList(state && state.misconceptions).length;
    var proofs = normList((prefs && prefs.proofs) || (state && state.proofs)).length;
    var mastered = nodes.filter(function (n) { return n.status === 'mastered'; }).length;
    return {
      nodes: nodes, edges: edges,
      stats: { total: nodes.length, mastered: mastered, shaky: nodes.length - mastered, proofs: proofs, misconceptions: mis },
      proofs: normList((prefs && prefs.proofs) || (state && state.proofs)),
      misconceptions: normList(state && state.misconceptions)
    };
  }
  function fetchSpine() {
    var mySid = sid();
    if (!mySid) return Promise.resolve(null);
    return fetch('/api/learning/spine?session_id=' + encodeURIComponent(mySid), { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) { return (d && d.ok !== false && d.spine && typeof d.spine === 'object') ? d.spine : null; })
      .catch(function () { return null; });
  }
  function nodeIsSolid(n) {
    var s = String(n && (n.status || '') || '').toLowerCase();
    return !!(n && (n.mastered === true || n.mastered === 1 || s === 'solid' || s === 'mastered' || s === 'strong' || (n.score !== undefined && Number(n.score) >= 80)));
  }
  function nodeIsShaky(n) {
    var s = String(n && (n.status || '') || '').toLowerCase();
    return !nodeIsSolid(n) && (s === 'shaky' || s === 'fading' || s === 'learning' || s === 'wobbly' || (n && n.score !== undefined && Number(n.score) >= 40 && Number(n.score) < 80));
  }
  function renderMindscape(host, spine) {
    host.textContent = '';
    spine = (spine && typeof spine === 'object' && Array.isArray(spine.nodes) && spine.nodes.length) ? spine : (spine && typeof spine === 'object' && (spine.stats || spine.edges) ? spine : synthSpine());
    if (!spine || typeof spine !== 'object') spine = synthSpine();
    var nodes = asArray(spine.nodes).filter(function (n) { return n && typeof n === 'object'; });
    if (!nodes.length && !spine) spine = synthSpine();
    if (!nodes.length) nodes = synthSpine().nodes;
    var edges = asArray(spine.edges);
    var stats = (spine.stats && typeof spine.stats === 'object') ? spine.stats : {};
    var solid = nodes.filter(nodeIsSolid).length;
    var shaky = nodes.filter(nodeIsShaky).length;
    var total = toInt(stats.total, nodes.length) || nodes.length;
    var proofs = asArray(spine.proofs).length || toInt(stats.proofs, 0);
    var ledger = normList(spine.misconceptions && normList(spine.misconceptions).length ? spine.misconceptions : (state && state.misconceptions));
    var top = el('div', 'zl-chip-row');
    top.appendChild(el('span', 'zl-chip zl-chip-soft', solid + ' of ' + total + ' solid'));
    if (shaky) top.appendChild(el('span', 'zl-chip zl-chip-soft', shaky + ' shaky'));
    top.appendChild(el('span', 'zl-chip zl-chip-soft', proofs + ' proof' + (proofs === 1 ? '' : 's')));
    if (ledger.length) top.appendChild(el('span', 'zl-chip zl-chip-soft', ledger.length + ' misconception' + (ledger.length === 1 ? '' : 's')));
    host.appendChild(top);
    var legend = el('div', 'zl-map-legend');
    legend.appendChild(el('span', 'zl-legend-item')); legend.lastChild.appendChild(el('span', 'zl-legend-dot is-solid')); legend.lastChild.appendChild(document.createTextNode('Solid'));
    legend.appendChild(el('span', 'zl-legend-item')); legend.lastChild.appendChild(el('span', 'zl-legend-dot is-shaky')); legend.lastChild.appendChild(document.createTextNode('Shaky'));
    legend.appendChild(el('span', 'zl-legend-item')); legend.lastChild.appendChild(el('span', 'zl-legend-dot is-new')); legend.lastChild.appendChild(document.createTextNode('New'));
    host.appendChild(legend);
    if (!nodes.length) {
      host.appendChild(el('p', 'zl-card-text', 'No concepts on your map yet. After a lesson or two, concepts and links appear here.'));
    } else {
      var groups = {};
      var order = [];
      nodes.forEach(function (n) {
        var topic = safeText(n.topic || 'General', 40) || 'General';
        if (!groups[topic]) { groups[topic] = []; order.push(topic); }
        groups[topic].push(n);
      });
      var grid = el('div', 'zl-map-grid');
      order.forEach(function (topic) {
        var g = el('div', 'zl-map-group');
        g.appendChild(el('div', 'zl-map-topic', topic));
        groups[topic].forEach(function (n) {
          var cls = nodeIsSolid(n) ? 'is-solid' : (nodeIsShaky(n) ? 'is-shaky' : 'is-new');
          var label = safeText(n.label || n.id || 'Concept', 90);
          var b = btn(label, 'zl-node ' + cls, function () {
            closeModal();
            ask(String(n.detail || label));
          }, { ariaLabel: (nodeIsSolid(n) ? 'Solid' : (nodeIsShaky(n) ? 'Shaky' : 'New')) + ' concept: ' + label + '. Resume it' });
          var meta = [];
          if (n.score !== undefined) meta.push(String(Math.round(Number(n.score))) + '%');
          if (n.proofs) meta.push(String(n.proofs) + ' proof');
          if (n.mastered) meta.push('mastered');
          if (meta.length) b.appendChild(el('span', 'zl-node-meta', meta.join(' - ')));
          g.appendChild(b);
        });
        grid.appendChild(g);
      });
      host.appendChild(grid);
    }
    if (edges.length) {
      var labels = {};
      nodes.forEach(function (n) { labels[String(n.id)] = safeText(n.label || n.id, 60); });
      var eb = el('div', 'zl-subblock');
      eb.appendChild(el('div', 'zl-label', 'Connections'));
      var eul = el('ul', 'zl-edge-list');
      edges.slice(0, 16).forEach(function (e) {
        if (!e) return;
        var from = labels[String(e.from)] || safeText(e.from || '', 40);
        var to = labels[String(e.to)] || safeText(e.to || '', 40);
        if (from && to) eul.appendChild(el('li', '', from + ' -> ' + to));
      });
      if (eul.children.length) { eb.appendChild(eul); host.appendChild(eb); }
    }
    if (ledger.length) {
      var lb = el('div', 'zl-subblock');
      lb.appendChild(el('div', 'zl-label', 'Misconception ledger'));
      var ul = el('ul', 'zl-plain-list');
      ledger.slice(0, 12).forEach(function (m) {
        var t = typeof m === 'string' ? m : safeText((m.wrong || m.label || m.topic || m.text || '') + (m.right ? ' -> ' + m.right : '') + (m.count ? ' (seen ' + m.count + 'x)' : ''), 200);
        if (t) ul.appendChild(el('li', '', t));
      });
      lb.appendChild(ul);
      host.appendChild(lb);
    }
    var phrases = listLabels((prefs && prefs.phrases) || (state && state.phrases), 12);
    if (phrases.length) {
      var pb = el('div', 'zl-subblock');
      pb.appendChild(el('div', 'zl-label', 'In your words'));
      var row = el('div', 'zl-chip-row');
      phrases.forEach(function (p) { row.appendChild(el('span', 'zl-chip zl-chip-soft', p)); });
      pb.appendChild(row);
      host.appendChild(pb);
    }
  }
  function openMindscape() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Loading your map...'));
    var modal = openModal({ title: 'Mindscape map', kicker: 'Knowledge spine', body: wrap, wide: true });
    fetchSpine().then(function (sp) {
      if (modalCtx !== modal) return;
      renderMindscape(wrap, sp);
    });
  }

  /* -- Proofs and passport -------------------------------------------- */
  function proofDateLabel(p) {
    var d = p && (p.date || p.at || p.earned_at || p.created_at);
    if (!d) return '';
    if (typeof d === 'number') return postcardDateLabel(d);
    var s = String(d);
    if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.slice(0, 10);
    var parsed = Date.parse(s);
    return isNaN(parsed) ? s.slice(0, 20) : postcardDateLabel(parsed);
  }
  function proofListEl(items, emptyText) {
    var host = el('div', 'zl-proof-list');
    var list = normList(items);
    if (!list.length) { host.appendChild(el('p', 'zl-form-status', emptyText)); return host; }
    list.forEach(function (p) {
      if (!p) return;
      var item = el('div', 'zl-proof-item');
      if (typeof p === 'string') { item.appendChild(el('p', 'zl-proof-title', safeText(p, 200))); host.appendChild(item); return; }
      var title = safeText(p.title || p.topic || p.label || 'Proof', 120);
      item.appendChild(el('div', 'zl-proof-title', title));
      var meta = [];
      if (p.topic && p.topic !== title) meta.push(safeText(p.topic, 60));
      var dl = proofDateLabel(p);
      if (dl) meta.push(dl);
      if (p.score !== undefined) meta.push(String(Math.round(Number(p.score))) + '%');
      if (meta.length) item.appendChild(el('div', 'zl-proof-meta', meta.join(' - ')));
      var quote = safeText(p.quote || p.text || p.note || '', 260);
      if (quote) item.appendChild(el('p', 'zl-proof-quote', '"' + quote + '"'));
      host.appendChild(item);
    });
    return host;
  }
  function renderProofs(host, proofs, passport) {
    host.textContent = '';
    var wrap = el('div', 'zl-proof-sections');
    var secA = el('div', 'zl-subblock');
    secA.appendChild(el('div', 'zl-kicker', 'Proofs, not points'));
    var pa = proofs;
    if (!normList(pa).length) {
      var prefsProofs = prefs && prefs.proofs;
      var stProofs = state && state.proofs;
      pa = normList(stProofs).length ? stProofs : prefsProofs;
    }
    secA.appendChild(proofListEl(pa, 'No proofs yet. Teach something back or close a transfer bridge to earn one.'));
    wrap.appendChild(secA);
    var secB = el('div', 'zl-subblock');
    secB.appendChild(el('div', 'zl-kicker', 'Learning passport'));
    var entries = passport;
    if (entries && typeof entries === 'object' && !Array.isArray(entries)) {
      var candidate = pickObj(entries, ['entries', 'items', 'list', 'passport']);
      if (candidate) entries = candidate;
    }
    if (!normList(entries).length && normList(pa).length) entries = pa;
    secB.appendChild(proofListEl(entries, 'Your passport is empty for now. Defend a topic to sign it off.'));
    wrap.appendChild(secB);
    host.appendChild(wrap);
  }
  function openProofs() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Loading proofs...'));
    openModal({ title: 'Proofs and passport', kicker: 'What you can prove', body: wrap, wide: true });
    function load() {
      fetch('/api/learning/proofs', { cache: 'no-store', credentials: 'same-origin' })
        .then(function (r) { return r.json().catch(function () { return {}; }); })
        .then(function (d) {
          if (!d || d.ok === false || (d.proofs === undefined && d.passport === undefined)) {
            var fallback = (prefs && prefs.proofs) || (state && state.proofs);
            renderProofs(wrap, fallback, fallback);
            return;
          }
          renderProofs(wrap, d.proofs, d.passport);
        })
        .catch(function () {
          var fallback = (prefs && prefs.proofs) || (state && state.proofs);
          renderProofs(wrap, fallback, fallback);
        });
    }
    load();
  }

  /* -- Course Forge --------------------------------------------------- */
  function renderCourseForge(host, courses, currentCourse, topicDefault) {
    host.textContent = '';
    var formRow = el('div', 'zl-course-forge-row');
    var topicIn = el('input', 'zl-input');
    topicIn.type = 'text';
    topicIn.placeholder = 'Course topic (optional)';
    topicIn.setAttribute('aria-label', 'Course topic');
    topicIn.value = topicDefault || '';
    formRow.appendChild(topicIn);
    formRow.appendChild(btn('Forge a course from this chat', 'zl-btn is-primary is-sm', function (ev, b) {
      markBusy(b, true, 'Forging...');
      api('course_forge', { action: 'create', topic: topicIn.value.trim() }).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { toast(errText(d, 'Could not forge a course yet.')); return; }
        var list = asArray(d.courses);
        var cur = d.course || (list.length ? list[list.length - 1] : null);
        if (!list.length && cur) list = [cur];
        toast('Course forged');
        refreshState();
        renderCourseForge(host, list, cur, topicIn.value.trim());
      });
    }));
    host.appendChild(formRow);
    var list = asArray(courses);
    if (currentCourse && !list.some(function (c) { return c && currentCourse && c.id === currentCourse.id; })) list = [currentCourse].concat(list);
    if (!list.length) {
      host.appendChild(el('p', 'zl-form-status', 'No courses yet. Forge one from this chat to get a short lesson sequence.'));
      return;
    }
    list.forEach(function (c) {
      if (!c || typeof c !== 'object') return;
      var card = el('div', 'zl-course');
      card.appendChild(el('div', 'zl-course-title', safeText(c.title || c.topic || 'Micro-course', 100)));
      if (c.topic) card.appendChild(el('div', 'zl-course-topic', safeText(c.topic, 80)));
      var lessons = asArray(c.lessons);
      if (lessons.length) {
        var ul = el('ol', 'zl-course-lessons');
        lessons.forEach(function (l, i) {
          if (!l) return;
          var li = el('li', 'zl-course-lesson' + (l.done ? ' is-done' : '') + (c.current !== undefined && String(c.current) === String(l.id || i) ? ' is-current' : ''));
          var lb = btn((l.done ? 'Done: ' : '') + safeText(l.title || l.prompt || ('Lesson ' + (i + 1)), 90), 'zl-link-btn zl-course-lesson-btn', function () {
            closeModal();
            ask(String(l.prompt || ('Teach me ' + (l.title || 'this lesson'))));
          }, { ariaLabel: 'Start lesson: ' + safeText(l.title || l.prompt || ('Lesson ' + (i + 1)), 90) });
          li.appendChild(lb);
          ul.appendChild(li);
        });
        card.appendChild(ul);
      }
      var row = el('div', 'zl-actions-row');
      row.appendChild(btn('Resume', 'zl-btn is-sm is-primary', function () {
        var cid = c.id;
        api('course_forge', { action: 'resume', course_id: cid }).then(function (d) {
          var cur = (d && d.course && typeof d.course === 'object') ? d.course : null;
          var lessonsCur = asArray((cur && cur.lessons) || lessons);
          var curIdx = cur && cur.current !== undefined ? toInt(cur.current, 0) : 0;
          var pick = lessonsCur[curIdx] || lessonsCur[0];
          closeModal();
          if (pick) ask(String(pick.prompt || ('Teach me ' + (pick.title || 'this lesson'))));
          else ask('Resume this course from the weakest topic and teach me the next lesson.');
        });
      }));
      row.appendChild(btn('Copy outline', 'zl-btn is-sm', function () {
        var lines = [safeText(c.title || c.topic || 'Course', 100)];
        asArray(c.lessons).forEach(function (l, i) { if (l) lines.push((i + 1) + '. ' + safeText(l.title || l.prompt || '', 120)); });
        copyText(lines.join('\n'));
      }));
      card.appendChild(row);
      host.appendChild(card);
    });
  }
  function openCourseForge() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Loading courses...'));
    var modal = openModal({ title: 'Course Forge', kicker: 'Turn this chat into a micro-course', body: wrap, wide: true });
    var topicDefault = (state && state.spec && state.spec.subject) || '';
    api('course_forge', { action: 'list' }).then(function (d) {
      if (modalCtx !== modal) return;
      var courses = (d && asArray(d.courses).length) ? d.courses : (state && state.course ? (Array.isArray(state.course) ? state.course : [state.course]) : []);
      renderCourseForge(wrap, courses, d && d.course, topicDefault);
    });
  }

  /* -- Question Swap -------------------------------------------------- */
  function swapQuestionsFromLesson(row) {
    var lesson = row ? lessonForRow(row) : null;
    if (!lesson) {
      var th = thread();
      var rows = th ? th.querySelectorAll('.msg.ai') : [];
      for (var i = rows.length - 1; i >= 0; i--) {
        var l = lessonForRow(rows[i]);
        if (l) { lesson = l; break; }
      }
    }
    var out = [];
    if (lesson) {
      if (lesson.pretest && lesson.pretest.question) out.push(lesson.pretest.question);
      if (lesson.predict && lesson.predict.question) out.push(lesson.predict.question);
      if (lesson.transfer && lesson.transfer.question) out.push(lesson.transfer.question);
      if (lesson.remember && lesson.remember.question) out.push(lesson.remember.question);
      if (lesson.detour && lesson.detour.question) out.push(lesson.detour.question);
    }
    if (out.length < 2) {
      var extra = ['Ask me to explain the main idea from this chat.', 'Ask me to apply the main idea to a new example.'];
      while (out.length < 2) out.push(extra[out.length]);
    }
    return out.slice(0, 2);
  }
  function renderSwapResults(host, d) {
    host.textContent = '';
    var r = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
    var list = Array.isArray(r.results) ? r.results : (Array.isArray(r.grades) ? r.grades : (Array.isArray(r.private_feedback) ? r.private_feedback : (Array.isArray(r.feedback) ? r.feedback : null)));
    if (list) {
      var overall = safeText(r.feedback || r.overall || '', 300);
      var avg = r.average;
      if (overall || avg !== undefined) {
        host.appendChild(el('p', 'zl-card-text zl-swap-overall', (avg !== undefined && avg !== null ? 'Average: ' + safeText(String(avg), 10) + '%. ' : '') + overall));
      }
      list.forEach(function (item, i) {
        var title = 'Question ' + (i + 1);
        var card;
        if (item && typeof item === 'object') card = renderResultBlock(Object.assign({ verdict: 'Your friend sees only that you showed up and sent.' }, item), { compact: true });
        else card = el('p', 'zl-card-text', safeText(item, 300));
        if (card) {
          card.insertBefore(el('div', 'zl-kicker', title), card.firstChild);
          host.appendChild(card);
        }
      });
      return;
    }
    if (hasResultFields(r)) {
      host.appendChild(renderResultBlock(r, {}));
      return;
    }
    if (r.feedback || r.message) { host.appendChild(el('p', 'zl-card-text', safeText(r.feedback || r.message, 400))); return; }
    host.appendChild(el('p', 'zl-form-status', 'No feedback came back yet. Try sending your answers again.'));
  }
  function openSwapModal(prefillCode) {
    closePopover();
    ui.swapInvites = ui.swapInvites || {};
    var prefillInvite = null;
    try {
      if (prefillCode) {
        var b64 = String(prefillCode).replace(/-/g, '+').replace(/_/g, '/');
        while (b64.length % 4) b64 += '=';
        var decoded = JSON.parse(decodeURIComponent(escape(atob(b64))));
        if (decoded && Array.isArray(decoded.questions)) prefillInvite = decoded;
      }
    } catch (e) { prefillInvite = null; }
    var wrap = el('div', 'zl-swap');
    var createSec = el('div', 'zl-subblock');
    createSec.appendChild(el('div', 'zl-kicker', 'Make two questions for a friend'));
    var topicIn = el('input', 'zl-input');
    topicIn.type = 'text';
    topicIn.placeholder = 'Topic (e.g. Fractions)';
    topicIn.setAttribute('aria-label', 'Swap topic');
    createSec.appendChild(topicIn);
    var q1 = el('textarea', 'zl-textarea'); q1.rows = 2; q1.placeholder = 'Question 1 for your friend';
    var q2 = el('textarea', 'zl-textarea'); q2.rows = 2; q2.placeholder = 'Question 2 for your friend';
    q1.setAttribute('aria-label', 'Question 1'); q2.setAttribute('aria-label', 'Question 2');
    createSec.appendChild(q1); createSec.appendChild(q2);
    var createRow = el('div', 'zl-actions-row');
    createRow.appendChild(btn("Use this lesson's questions", 'zl-btn is-sm', function () {
      var qs = swapQuestionsFromLesson(null);
      q1.value = qs[0] || ''; q2.value = qs[1] || '';
    }));
    createRow.appendChild(btn('Create swap link', 'zl-btn is-primary is-sm', function (ev, b) {
      var questions = [q1.value.trim(), q2.value.trim()].filter(Boolean);
      if (questions.length < 2) { toast('Write two questions first.'); return; }
      markBusy(b, true, 'Making link...');
      api('swap_create', { topic: topicIn.value.trim(), questions: questions }).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { toast(errText(d, 'Could not create a swap link yet.')); return; }
        var code = d.code || '';
        var token = '';
        try { token = btoa(unescape(encodeURIComponent(JSON.stringify({ code: code, topic: topicIn.value.trim(), questions: questions })))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, ''); } catch (e) { token = ''; }
        var link = token ? (location.origin + location.pathname + location.search + '#zl-swap=' + encodeURIComponent(token))
          : (d.link ? absLink(d.link) : (location.origin + location.pathname + location.search + '#zl-swap=' + encodeURIComponent(code)));
        if (!code && link.indexOf('=') >= 0) code = decodeURIComponent(link.split('=').pop() || '');
        if (code) ui.swapInvites[code] = { questions: questions, topic: topicIn.value.trim() };
        var out = el('div', 'zl-link-row');
        var inp = el('input', 'zl-input'); inp.type = 'text'; inp.readOnly = true; inp.value = link;
        inp.setAttribute('aria-label', 'Swap link');
        out.appendChild(inp);
        out.appendChild(btn('Copy link', 'zl-btn is-sm', function () { copyText(link); }));
        createRow.parentNode.insertBefore(out, createRow.nextSibling);
        toast('Swap link ready. Shared status is only shown up and sent.');
        refreshState();
      });
    }));
    createSec.appendChild(createRow);
    createSec.appendChild(el('p', 'zl-form-status', 'A friend opens the link, answers in their own chat, and Zivo grades privately. Shared status is only shown up and sent.'));
    wrap.appendChild(createSec);

    var answerSec = el('div', 'zl-subblock');
    answerSec.appendChild(el('div', 'zl-kicker', 'Answer a swap'));
    var codeIn = el('input', 'zl-input');
    codeIn.type = 'text';
    codeIn.placeholder = 'Swap code from your friend';
    codeIn.setAttribute('aria-label', 'Swap code');
    codeIn.value = prefillCode ? safeText(prefillCode, 120) : '';
    answerSec.appendChild(codeIn);
    var questionInputs = [], answerInputs = [];
    for (var i = 0; i < 2; i++) {
      var qi = el('textarea', 'zl-textarea');
      qi.rows = 2;
      qi.placeholder = 'Question ' + (i + 1) + ' from your friend';
      qi.setAttribute('aria-label', 'Friend question ' + (i + 1));
      answerSec.appendChild(qi);
      questionInputs.push(qi);
      var ai = el('textarea', 'zl-textarea');
      ai.rows = 2;
      ai.placeholder = 'Your answer to question ' + (i + 1);
      ai.setAttribute('aria-label', 'Answer ' + (i + 1));
      answerSec.appendChild(ai);
      answerInputs.push(ai);
    }
    var ansStatus = el('p', 'zl-form-status', '');
    var resultHost = el('div', 'zl-swap-results');
    var ansRow = el('div', 'zl-actions-row');
    ansRow.appendChild(btn('Send answers', 'zl-btn is-primary is-sm', function (ev, b) {
      var code = codeIn.value.trim();
      if (code && ui.swapInvites[code]) {
        var mine = ui.swapInvites[code];
        if (!questionInputs[0].value.trim()) questionInputs[0].value = (mine.questions && mine.questions[0]) || '';
        if (!questionInputs[1].value.trim()) questionInputs[1].value = (mine.questions && mine.questions[1]) || '';
      }
      var questions = questionInputs.map(function (x) { return x.value.trim(); });
      var answers = answerInputs.map(function (x) { return x.value.trim(); });
      if (questions.filter(Boolean).length < 2) { ansStatus.textContent = 'Paste both questions from your friend first.'; return; }
      if (!answers.some(Boolean)) { ansStatus.textContent = 'Write at least one answer.'; return; }
      markBusy(b, true, 'Sending...');
      api('swap_grade', { questions: questions, answers: answers, topic: topicIn.value.trim() || code }).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { ansStatus.textContent = errText(d, 'Could not grade those answers right now.'); return; }
        ansStatus.textContent = 'Feedback is private to you.';
        renderSwapResults(resultHost, d);
        refreshState();
      });
    }));
    ansRow.appendChild(btn('Close', 'zl-btn is-sm', function () { modal.close(); }));
    answerSec.appendChild(ansRow);
    answerSec.appendChild(ansStatus);
    answerSec.appendChild(resultHost);
    wrap.appendChild(answerSec);
    if (prefillInvite) {
      try {
        if (prefillInvite.code) codeIn.value = prefillInvite.code;
        if (prefillInvite.topic && !topicIn.value) topicIn.value = prefillInvite.topic;
        (prefillInvite.questions || []).slice(0, 2).forEach(function (q, i) { if (questionInputs[i] && !questionInputs[i].value) questionInputs[i].value = q; });
      } catch (e) {}
    }
    var modal = openModal({ title: 'Question Swap', kicker: 'Learn with a friend', body: wrap, wide: true });
    if (prefillCode) {
      setTimeout(function () {
        try { if (codeIn) codeIn.focus({ preventScroll: true }); } catch (e) {}
      }, 30);
    }
  }

  /* -- Mic helper for modals ------------------------------------------ */
  function bindMicButton(button, target, opts) {
    if (!button || !target) return;
    opts = opts || {};
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { button.hidden = true; return; }
    var rec = null, on = false, base = '';
    button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', function () {
      if (on) {
        on = false;
        if (rec) { try { rec.stop(); } catch (e) {} }
        button.textContent = 'Speak'; button.classList.remove('is-live'); button.setAttribute('aria-pressed', 'false');
        return;
      }
      base = target.value ? target.value.trim() + ' ' : '';
      on = true;
      button.textContent = 'Stop mic'; button.classList.add('is-live'); button.setAttribute('aria-pressed', 'true');
      rec = recordSpeech({
        lang: 'en-US',
        onInterim: function (t) { target.value = base + t; if (opts.onUpdate) opts.onUpdate(); },
        onDone: function (t) { if (t) { target.value = base + t; if (opts.onUpdate) opts.onUpdate(); } on = false; button.textContent = 'Speak'; button.classList.remove('is-live'); button.setAttribute('aria-pressed', 'false'); },
        onError: function () { on = false; button.textContent = 'Speak'; button.classList.remove('is-live'); toast('Mic did not work. Type instead.'); }
      });
      if (!rec || !rec.supported) { on = false; button.textContent = 'Speak'; button.classList.remove('is-live'); toast('Voice typing is not available here. Type instead.'); }
    });
  }

  /* -- Monday Call ---------------------------------------------------- */
  function mondayPrefs() {
    var m = (prefs && prefs.monday && typeof prefs.monday === 'object') ? prefs.monday : {};
    var wd = toInt(m.weekday, 0);
    if (wd < 0 || wd > 6) wd = 0;
    var hr = toInt(m.hour, 18);
    if (hr < 0 || hr > 23) hr = 18;
    return { enabled: m.enabled !== false && m.enabled !== 0, weekday: wd, hour: hr };
  }
  function openMondayModal() {
    closePopover();
    var mp = mondayPrefs();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Set a short weekly call that revisits last week and looks ahead. No scores, no streak pressure.'));
    var enLab = el('label', 'zl-toggle');
    var en = document.createElement('input'); en.type = 'checkbox'; en.checked = !!mp.enabled;
    var enTx = el('span', 'zl-toggle-text');
    enTx.appendChild(el('b', '', 'Monday Call'));
    enTx.appendChild(el('small', '', 'A 3-minute checklist: three questions, one teach-back, one preview.'));
    enLab.appendChild(en); enLab.appendChild(enTx);
    wrap.appendChild(enLab);
    var dayField = el('label', 'zl-field'); dayField.appendChild(el('span', 'zl-label', 'Day'));
    var day = el('select', 'zl-select');
    ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].forEach(function (n, i) {
      var o = el('option', '', n); o.value = String(i); if (i === mp.weekday) o.selected = true; day.appendChild(o);
    });
    dayField.appendChild(day); wrap.appendChild(dayField);
    var hourField = el('label', 'zl-field'); hourField.appendChild(el('span', 'zl-label', 'Time'));
    var hour = el('select', 'zl-select');
    for (var h = 0; h < 24; h++) {
      var label = (h < 10 ? '0' : '') + h + ':00';
      var o2 = el('option', '', label); o2.value = String(h); if (h === mp.hour) o2.selected = true; hour.appendChild(o2);
    }
    hourField.appendChild(hour); wrap.appendChild(hourField);
    var status = el('p', 'zl-form-status', '');
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Save schedule', 'zl-btn', function (ev, b) {
      markBusy(b, true, 'Saving...');
      api('monday_schedule', { enabled: en.checked, weekday: Number(day.value) || 0, hour: Number(hour.value) || 0 }).then(function (d) {
        markBusy(b, false);
        if (d && d.ok === false) { status.textContent = errText(d, 'Could not save the schedule.'); return; }
        status.textContent = en.checked ? 'Saved. Monday Call is on.' : 'Saved. Monday Call is off.';
        toast('Monday Call schedule saved');
        refreshState().then(function () { checkMondayStatus(); });
      });
    }));
    row.appendChild(btn('Start now', 'zl-btn is-primary', function () {
      ctx.close();
      openMondayCall();
    }));
    row.appendChild(btn('Close', 'zl-btn', function () { ctx.close(); }));
    wrap.appendChild(row);
    wrap.appendChild(status);
    var ctx = openModal({ title: 'Monday Call', kicker: 'A weekly retrieval check-in', body: wrap });
  }
  function appendCallSummary(summary) {
    var th = thread();
    if (!th) return;
    var card = el('div', 'zl-call-summary');
    card.setAttribute('role', 'article');
    card.setAttribute('aria-label', 'Monday Call summary');
    card.appendChild(el('div', 'zl-kicker', 'Monday Call summary'));
    card.appendChild(el('h3', 'zl-call-summary-title', 'You showed up. That counts.'));
    card.appendChild(el('p', 'zl-card-text', summary.total ? ('You recalled ' + summary.correct + ' of ' + summary.total + ' check-in questions.') : 'No due questions today. Here is the preview.'));
    if (summary.preview) card.appendChild(el('p', 'zl-card-text zl-meta', 'Next preview: ' + safeText(summary.preview, 300)));
    if (summary.rows && summary.rows.length) {
      var ul = el('ul', 'zl-plain-list');
      summary.rows.forEach(function (r) { if (r) ul.appendChild(el('li', '', r)); });
      card.appendChild(ul);
    }
    th.appendChild(card);
    try { card.scrollIntoView({ block: 'end', behavior: 'smooth' }); } catch (e) {}
  }
  function openMondayCall() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Getting your Monday Call ready...'));
    var summary = { total: 0, correct: 0, rows: [], preview: '' };
    var modal = openModal({
      title: 'Monday Call', kicker: 'Three questions, one teach-back, one preview', body: wrap, wide: true,
      onClose: function () { try { stopSpeak(); } catch (e) {} }
    });
    api('monday_start', {}).then(function (d) {
      if (modalCtx !== modal) return;
      wrap.textContent = '';
      if (!d || d.ok === false) {
        wrap.appendChild(el('p', 'zl-card-text', 'Could not start a Monday Call right now. Try again in a moment.'));
        var r = el('div', 'zl-actions-row');
        r.appendChild(btn('Retry', 'zl-btn is-primary', function () { openMondayCall(); }));
        r.appendChild(btn('Close', 'zl-btn', function () { modal.close(); }));
        wrap.appendChild(r);
        return;
      }
      var bundle = (d.bundle && typeof d.bundle === 'object') ? d.bundle : d;
      var questions = asArray(bundle.questions).filter(function (q) { return q && typeof q === 'object' && (q.prompt || q.question); });
      var teachBack = bundle.teach_back || (bundle.teachBack) || null;
      var preview = safeText(bundle.preview || d.preview || '', 400);
      summary.total = questions.length;
      summary.preview = preview;
      var host = el('div', 'zl-call-stage');
      wrap.appendChild(host);
      var idx = 0;
      function finish() {
        try { stopSpeak(); } catch (e) {}
        if (teachBack && !summary.teachDone && !summary.teachSkipped) summary.rows.push('Teach-back: ' + (summary.teachNote || 'completed'));
        modal.close();
        appendCallSummary(summary);
        ui.callDismissed = true;
        ui.callDue = null;
        renderCallCard();
        toast('Monday Call done');
        refreshState();
      }
      function renderTeachBack() {
        if (!teachBack) { finish(); return; }
        var tbPrompt = typeof teachBack === 'string' ? teachBack : safeText(teachBack.prompt || teachBack.question || (teachBack.text) || 'Teach back one idea from last week in your own words.', 240);
        host.textContent = '';
        host.appendChild(el('div', 'zl-kicker', 'Last step - teach it back'));
        host.appendChild(el('p', 'zl-card-title', tbPrompt));
        var ta = el('textarea', 'zl-textarea');
        ta.rows = 3;
        ta.placeholder = 'Explain it simply, in your own words...';
        ta.setAttribute('aria-label', 'Teach-back answer');
        host.appendChild(ta);
        var tools = el('div', 'zl-tb-tools');
        var mic = btn('Speak', 'zl-btn is-sm zl-mic-btn', null, { ariaLabel: 'Speak your teach-back' });
        tools.appendChild(mic);
        host.appendChild(tools);
        bindMicButton(mic, ta, {});
        var status = el('p', 'zl-form-status', '');
        var row = el('div', 'zl-actions-row');
        var tbId = (teachBack && typeof teachBack === 'object' && teachBack.item_id) ? teachBack.item_id : (typeof teachBack === 'object' && teachBack.id ? teachBack.id : 'teach_back');
        row.appendChild(btn('Finish call', 'zl-btn is-primary', function (ev, b) {
          var text = ta.value.trim();
          if (!text) { ta.focus(); return; }
          markBusy(b, true, 'Sending...');
          api('teachback', { kind: 'teachback', text: text }).then(function (res) {
            markBusy(b, false);
            summary.teachDone = true;
            summary.teachNote = 'sent';
            var r = (res && res.result && typeof res.result === 'object') ? res.result : (res || {});
            summary.rows.push('Teach-back: ' + safeText(r.feedback || r.verdict || (r.score !== undefined ? (Math.round(Number(r.score)) + '/100') : 'sent'), 180));
            finish();
          }, function () { markBusy(b, false); finish(); });
        }));
        row.appendChild(btn('Skip', 'zl-btn', function () { summary.teachSkipped = true; finish(); }));
        host.appendChild(row);
        host.appendChild(status);
      }
      function renderQuestion() {
        var q = questions[idx];
        if (!q) { renderTeachBack(); return; }
        host.textContent = '';
        host.appendChild(el('div', 'zl-kicker', 'Question ' + (idx + 1) + ' of ' + questions.length + (q.kind ? ' - ' + safeText(q.kind, 30) : '')));
        var prompt = safeText(q.prompt || q.question || '', 400);
        host.appendChild(el('p', 'zl-card-title', prompt));
        var ta = el('textarea', 'zl-textarea');
        ta.rows = 2;
        ta.placeholder = 'Answer from memory, or say it...';
        ta.setAttribute('aria-label', 'Monday Call answer');
        host.appendChild(ta);
        var tools = el('div', 'zl-tb-tools');
        var mic = btn('Speak', 'zl-btn is-sm zl-mic-btn', null, { ariaLabel: 'Speak your answer' });
        tools.appendChild(mic);
        tools.appendChild(btn('Replay question', 'zl-link-btn', function () { speak(prompt, { lang: (prefs && prefs.tts_lang) || 'en-US' }); }));
        host.appendChild(tools);
        bindMicButton(mic, ta, {});
        var fbHost = el('div', 'zl-call-feedback');
        fbHost.setAttribute('aria-live', 'polite');
        host.appendChild(fbHost);
        var row = el('div', 'zl-actions-row');
        var submitBtn = btn('Submit answer', 'zl-btn is-primary', function (ev, b) {
          var text = ta.value.trim();
          if (!text) { ta.focus(); return; }
          markBusy(b, true, 'Checking...');
          api('monday_answer', { item_id: q.item_id !== undefined ? q.item_id : q.id, answer: text }).then(function (res) {
            markBusy(b, false);
            stopSpeak();
            ta.disabled = true; b.disabled = true;
            fbHost.textContent = '';
            if (!res || res.ok === false) {
              fbHost.appendChild(el('p', 'zl-feedback is-bad', errText(res, 'Could not check that answer right now.')));
              summary.rows.push('Question ' + (idx + 1) + ': recorded (offline)');
            } else {
              var r = (res.result && typeof res.result === 'object') ? res.result : res;
              var ok = r.correct !== undefined ? !!r.correct : (r.score !== undefined && Number(r.score) >= 60);
              if (ok) summary.correct += 1;
              fbHost.appendChild(el('p', 'zl-feedback ' + (ok ? 'is-ok' : 'is-bad'), safeText(r.feedback || r.verdict || (ok ? 'Correct.' : 'Not quite yet.'), 260)));
              if (r.explanation) fbHost.appendChild(el('p', 'zl-card-text zl-mini-lesson', safeText(r.explanation, 280)));
              if (r.correct_answer && !ok) fbHost.appendChild(el('p', 'zl-card-text zl-answer-line', 'Answer: ' + safeText(r.correct_answer, 200)));
              if (r.rows || r.score !== undefined || r.model || r.gap) fbHost.appendChild(renderResultBlock(r, { compact: true }));
              summary.rows.push('Question ' + (idx + 1) + ': ' + safeText((ok ? 'recalled' : 'needs review') + (r.feedback ? ' - ' + r.feedback : ''), 200));
            }
            idx += 1;
            row.textContent = '';
            row.appendChild(btn(idx < questions.length ? 'Next question' : 'Continue', 'zl-btn is-primary', function () {
              if (idx < questions.length) {
                renderQuestion();
                var nextQ = questions[idx];
                speak(nextQ && (nextQ.prompt || nextQ.question) || '', { lang: (prefs && prefs.tts_lang) || 'en-US' });
              } else renderTeachBack();
            }));
          });
        });
        row.appendChild(submitBtn);
        row.appendChild(btn('End call', 'zl-btn', function () { modal.close(); }));
        host.appendChild(row);
        if (prompt) speak(prompt, { lang: (prefs && prefs.tts_lang) || 'en-US' });
      }
      if (!questions.length) {
        wrap.appendChild(el('p', 'zl-card-text', 'No questions are due for a call today.' + (preview ? ' Preview: ' + preview : '')));
        var row0 = el('div', 'zl-actions-row');
        row0.appendChild(btn('Done', 'zl-btn is-primary', function () { summary.teachSkipped = true; finish(); }));
        wrap.appendChild(row0);
        return;
      }
      renderQuestion();
    });
  }

  /* -- Class Mode ----------------------------------------------------- */
  function classListFrom(d) {
    var list = [];
    if (d && Array.isArray(d.classes)) list = d.classes;
    else if (d && d.class && typeof d.class === 'object') list = [d.class];
    else if (state && Array.isArray(state.classes)) list = state.classes;
    else if (state && state.classes && typeof state.classes === 'object') list = normList(state.classes);
    return list.filter(function (c) { return c && typeof c === 'object'; });
  }
  function classRowList(d) {
    if (!d || typeof d !== 'object') return [];
    var src = d.students || d.rows || d.grid || (d.results && (d.results.students || d.results.rows || d.results.grid)) || d.results || [];
    if (Array.isArray(src)) return src;
    if (src && typeof src === 'object') return normList(src);
    return [];
  }
  function openClassModal() {
    closePopover();
    var wrap = el('div', 'zl-form');
    var classes = classListFrom(null);
    var selectedId = classes.length ? (classes[0].id || '') : '';
    var status = el('p', 'zl-form-status', '');

    var createSec = el('div', 'zl-subblock');
    createSec.appendChild(el('div', 'zl-kicker', 'Create a class'));
    var nameIn = el('input', 'zl-input'); nameIn.type = 'text'; nameIn.placeholder = 'Class name (e.g. 10B Science)';
    nameIn.setAttribute('aria-label', 'Class name');
    createSec.appendChild(nameIn);
    var createRow = el('div', 'zl-actions-row');
    createRow.appendChild(btn('Create class', 'zl-btn is-primary is-sm', function (ev, b) {
      var name = nameIn.value.trim();
      if (!name) { nameIn.focus(); return; }
      markBusy(b, true, 'Creating...');
      api('class_create', { name: name }).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { status.textContent = errText(d, 'Could not create that class yet.'); return; }
        classes = classListFrom(d);
        if (!classes.length && d.name) classes = [{ id: d.id || d.class_id || d.name, name: d.name }];
        if (classes.length) selectedId = classes[classes.length - 1].id || classes[classes.length - 1].class_id || '';
        nameIn.value = '';
        status.textContent = 'Class created.';
        renderClassSelect();
        toast('Class created');
        refreshState();
      });
    }));
    createSec.appendChild(createRow);
    wrap.appendChild(createSec);

    var pickField = el('label', 'zl-field');
    pickField.appendChild(el('span', 'zl-label', 'Active class'));
    var sel = el('select', 'zl-select'); sel.setAttribute('aria-label', 'Active class');
    pickField.appendChild(sel);
    wrap.appendChild(pickField);
    function renderClassSelect() {
      sel.textContent = '';
      if (!classes.length) { var o = el('option', '', 'No class yet'); o.value = ''; sel.appendChild(o); return; }
      classes.forEach(function (c) {
        var cid = c.id !== undefined ? c.id : (c.class_id !== undefined ? c.class_id : c.name);
        var o2 = el('option', '', safeText(c.name || c.title || String(cid), 60));
        o2.value = String(cid);
        if (String(cid) === String(selectedId)) o2.selected = true;
        sel.appendChild(o2);
      });
      if (!selectedId) selectedId = sel.value;
    }
    renderClassSelect();
    sel.addEventListener('change', function () { selectedId = sel.value; });

    var assignSec = el('div', 'zl-subblock');
    assignSec.appendChild(el('div', 'zl-kicker', 'Assign a lesson or exam objective'));
    var aTitle = el('input', 'zl-input'); aTitle.type = 'text'; aTitle.placeholder = 'Lesson or objective title'; aTitle.setAttribute('aria-label', 'Assignment title');
    var aPrompt = el('textarea', 'zl-textarea'); aPrompt.rows = 2; aPrompt.placeholder = 'What should students do or understand?'; aPrompt.setAttribute('aria-label', 'Assignment prompt');
    var aDue = el('input', 'zl-input'); aDue.type = 'text'; aDue.placeholder = 'Due (e.g. Friday)'; aDue.setAttribute('aria-label', 'Assignment due date');
    assignSec.appendChild(aTitle); assignSec.appendChild(aPrompt); assignSec.appendChild(aDue);
    var assignRow = el('div', 'zl-actions-row');
    assignRow.appendChild(btn('Assign', 'zl-btn is-sm', function (ev, b) {
      if (!selectedId) { status.textContent = 'Create a class first.'; return; }
      if (!aTitle.value.trim() && !aPrompt.value.trim()) { aTitle.focus(); return; }
      markBusy(b, true, 'Assigning...');
      api('class_assign', { class_id: selectedId, title: aTitle.value.trim(), prompt: aPrompt.value.trim(), due: aDue.value.trim() }).then(function (d) {
        markBusy(b, false);
        if (d && d.ok === false) { status.textContent = errText(d, 'Could not assign that yet.'); return; }
        status.textContent = 'Assignment saved.';
        toast('Assigned');
        refreshState();
      });
    }));
    assignSec.appendChild(assignRow);
    wrap.appendChild(assignSec);

    var recordSec = el('div', 'zl-subblock');
    recordSec.appendChild(el('div', 'zl-kicker', 'Record a student check'));
    var sRow = el('div', 'zl-class-inline');
    var sName = el('input', 'zl-input'); sName.type = 'text'; sName.placeholder = 'Student name or code'; sName.setAttribute('aria-label', 'Student name');
    var sMastery = el('input', 'zl-input zl-input-num'); sMastery.type = 'number'; sMastery.min = '0'; sMastery.max = '100'; sMastery.placeholder = 'Mastery %'; sMastery.setAttribute('aria-label', 'Mastery percent');
    sRow.appendChild(sName); sRow.appendChild(sMastery);
    var sWeak = el('input', 'zl-input'); sWeak.type = 'text'; sWeak.placeholder = 'Weak spots or misconception'; sWeak.setAttribute('aria-label', 'Weak spots');
    recordSec.appendChild(sRow); recordSec.appendChild(sWeak);
    var recordRow = el('div', 'zl-actions-row');
    recordRow.appendChild(btn('Record', 'zl-btn is-sm', function (ev, b) {
      if (!selectedId) { status.textContent = 'Create a class first.'; return; }
      if (!sName.value.trim()) { sName.focus(); return; }
      markBusy(b, true, 'Recording...');
      api('class_record', { class_id: selectedId, student: sName.value.trim(), mastery: Number(sMastery.value) || 0, weak: sWeak.value.trim() }).then(function (d) {
        markBusy(b, false);
        if (d && d.ok === false) { status.textContent = errText(d, 'Could not record that yet.'); return; }
        status.textContent = 'Student check recorded.';
        sName.value = ''; sMastery.value = ''; sWeak.value = '';
        toast('Recorded');
        refreshState();
      });
    }));
    recordSec.appendChild(recordRow);
    wrap.appendChild(recordSec);

    var resultsSec = el('div', 'zl-subblock');
    resultsSec.appendChild(el('div', 'zl-kicker', 'Class results'));
    var gridHost = el('div', 'zl-class-results');
    var digestHost = el('div', 'zl-digest');
    var resRow = el('div', 'zl-actions-row');
    resRow.appendChild(btn('Show results', 'zl-btn is-sm', function (ev, b) {
      if (!selectedId) { status.textContent = 'Create a class first.'; return; }
      markBusy(b, true, 'Loading...');
      api('class_results', { class_id: selectedId }).then(function (d) {
        markBusy(b, false);
        if (!d || d.ok === false) { gridHost.textContent = ''; gridHost.appendChild(el('p', 'zl-form-status', errText(d, 'Could not load results yet.'))); return; }
        renderClassResults(gridHost, d, selectedId);
      });
    }));
    resRow.appendChild(btn('Parent digest', 'zl-btn is-sm', function (ev, b) {
      if (!selectedId) { status.textContent = 'Create a class first.'; return; }
      markBusy(b, true, 'Writing...');
      api('class_digest', { class_id: selectedId }).then(function (d) {
        markBusy(b, false);
        digestHost.textContent = '';
        var text = (d && (d.digest || d.text || d.message || (d.result && d.result.digest))) || '';
        if (!text) { digestHost.appendChild(el('p', 'zl-form-status', errText(d, 'No digest came back yet.'))); return; }
        digestHost.appendChild(el('div', 'zl-label', 'Plain-language parent digest'));
        digestHost.appendChild(el('p', 'zl-digest-text', safeText(text, 1200)));
        digestHost.appendChild(btn('Copy digest', 'zl-btn is-sm', function () { copyText(text); }));
      });
    }));
    resRow.appendChild(btn('Delete class', 'zl-btn is-sm', function (ev, b) {
      if (!selectedId) { status.textContent = 'Create a class first.'; return; }
      if (b.dataset.confirm !== '1') { b.dataset.confirm = '1'; b.textContent = 'Confirm delete'; return; }
      b.disabled = true;
      api('class_delete', { class_id: selectedId }).then(function (d) {
        b.disabled = false; b.dataset.confirm = ''; b.textContent = 'Delete class';
        if (!d || d.ok === false) { status.textContent = errText(d, 'Could not delete that class.'); return; }
        status.textContent = 'Class deleted.';
        toast('Class deleted');
        refreshState();
      });
    }));
    resultsSec.appendChild(resRow);
    resultsSec.appendChild(gridHost);
    resultsSec.appendChild(digestHost);
    wrap.appendChild(resultsSec);
    var closeRow = el('div', 'zl-actions-row');
    closeRow.appendChild(btn('Close', 'zl-btn', function () { modal.close(); }));
    wrap.appendChild(closeRow);
    wrap.appendChild(status);
    var modal = openModal({ title: 'Class Mode', kicker: 'Assign, observe, re-teach', body: wrap, wide: true });
    function renderClassResults(host, d, cid) {
      host.textContent = '';
      var rows = classRowList(d);
      var bands = pickObj(d, ['predicted_bands', 'bands']) || pickObj(d.results || {}, ['predicted_bands', 'bands']);
      if (rows.length) {
        var grid = el('div', 'zl-class-grid');
        var head = el('div', 'zl-class-row is-head');
        ['Student', 'Mastery', 'Predicted', 'Weak spots'].forEach(function (h) { head.appendChild(el('span', '', h)); });
        grid.appendChild(head);
        rows.forEach(function (r) {
          if (!r || typeof r !== 'object') return;
          var name = safeText(r.student || r.name || r.student_name || r.label || '', 60);
          var mastery = pickObj(r, ['mastery_pct', 'mastery', 'pct', 'score', 'mastery_percent']);
          var band = pickObj(r, ['predicted_band', 'band', 'predicted', 'grade']);
          var weak = pickObj(r, ['weak', 'weak_spots', 'weak_spots_text', 'misconception', 'weak_spot']);
          if (weak && Array.isArray(weak)) weak = weak.join('; ');
          if (band && typeof band === 'object') band = band.label || band.band || band.grade || '';
          var line = el('div', 'zl-class-row');
          line.appendChild(el('span', 'zl-class-name', name || 'Student'));
          line.appendChild(el('span', '', mastery !== null ? (String(Math.round(Number(mastery))) + '%') : '-'));
          line.appendChild(el('span', '', safeText(band || '-', 30)));
          line.appendChild(el('span', 'zl-class-weak', safeText(weak || '-', 120)));
          grid.appendChild(line);
        });
        host.appendChild(grid);
      }
      if (bands) {
        var bl = el('div', 'zl-subblock');
        bl.appendChild(el('div', 'zl-label', 'Predicted bands'));
        var brow = el('div', 'zl-chip-row');
        if (Array.isArray(bands)) {
          bands.forEach(function (b) {
            var t = typeof b === 'string' ? b : safeText(b && (b.label || b.band || b.grade) || '', 40);
            if (t) brow.appendChild(el('span', 'zl-chip zl-chip-soft', t));
          });
        } else if (typeof bands === 'object') {
          Object.keys(bands).forEach(function (k) { brow.appendChild(el('span', 'zl-chip zl-chip-soft', safeText(k + ': ' + bands[k], 60))); });
        }
        bl.appendChild(brow);
        host.appendChild(bl);
      }
      var mis = normList(pickObj(d, ['common_misconceptions', 'misconceptions', 'common']) || pickObj(d.results || {}, ['common_misconceptions', 'misconceptions', 'common']) || []);
      if (mis.length) {
        var ml = el('div', 'zl-subblock');
        ml.appendChild(el('div', 'zl-label', 'Common misconceptions'));
        var ul = el('ul', 'zl-plain-list');
        mis.slice(0, 10).forEach(function (m) {
          var t = typeof m === 'string' ? m : safeText((m.weak || m.wrong || m.label || m.topic || m.text || '') + (m.count ? ' (' + m.count + 'x)' : ''), 200);
          if (t) ul.appendChild(el('li', '', t));
        });
        ml.appendChild(ul);
        host.appendChild(ml);
      }
      var reteach = asArray(pickObj(d, ['reteach_prompts', 're_teach_prompts', 'prompts', 'reteach']) || pickObj(d.results || {}, ['reteach_prompts', 're_teach_prompts', 'prompts', 'reteach']) || []);
      if (reteach.length) {
        var rl = el('div', 'zl-subblock');
        rl.appendChild(el('div', 'zl-label', 'Re-teach prompts'));
        var rrow = el('div', 'zl-chip-row');
        reteach.slice(0, 8).forEach(function (p) {
          var prompt = typeof p === 'string' ? p : safeText(p && (p.prompt || p.text || p.label) || '', 160);
          if (!prompt) return;
          var label = (p && typeof p === 'object' && (p.label || p.title)) ? safeText(p.label || p.title, 50) : safeText(prompt.slice(0, 40), 44);
          rrow.appendChild(btn(label, 'zl-chip zl-chip-btn', function () {
            modal.close();
            ask(prompt);
          }, { ariaLabel: 'Re-teach: ' + prompt }));
        });
        rl.appendChild(rrow);
        host.appendChild(rl);
      }
      if (!rows.length && !bands && !mis.length && !reteach.length) {
        host.appendChild(el('p', 'zl-form-status', 'No results yet. Record a student check first, then show results.'));
      }
    }
    /* try to preload existing results quietly if a class already exists */
    if (selectedId) {
      api('class_results', { class_id: selectedId }).then(function (d) {
        if (modalCtx !== modal) return;
        if (d && d.ok !== false && (classRowList(d).length || d.predicted_bands || d.common_misconceptions)) renderClassResults(gridHost, d, selectedId);
      });
    }
  }

  /* -- Topic Watch ---------------------------------------------------- */
  function watchItems() {
    return normList((state && state.watch) || []).filter(function (w) { return w && typeof w === 'object' && (w.topic || w.title || w.id); });
  }
  function openWatchModal() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Follow a topic or feed. Get a 60-second brief linked to what you are studying, plus one question.'));
    var addRow = el('div', 'zl-class-inline');
    var topicIn = el('input', 'zl-input'); topicIn.type = 'text'; topicIn.placeholder = 'Topic (e.g. climate news)'; topicIn.setAttribute('aria-label', 'Topic to watch');
    var urlIn = el('input', 'zl-input'); urlIn.type = 'url'; urlIn.placeholder = 'Feed or page URL (optional)'; urlIn.setAttribute('aria-label', 'Feed URL optional');
    addRow.appendChild(topicIn); addRow.appendChild(urlIn);
    wrap.appendChild(addRow);
    var status = el('p', 'zl-form-status', '');
    var addBtnRow = el('div', 'zl-actions-row');
    addBtnRow.appendChild(btn('Add topic', 'zl-btn is-primary is-sm', function (ev, b) {
      var topic = topicIn.value.trim();
      if (!topic) { topicIn.focus(); return; }
      markBusy(b, true, 'Adding...');
      api('topic_watch_add', { topic: topic, url: urlIn.value.trim() }).then(function (d) {
        markBusy(b, false);
        if (d && d.ok === false) { status.textContent = errText(d, 'Could not add that topic yet.'); return; }
        topicIn.value = ''; urlIn.value = '';
        status.textContent = 'Topic added.';
        if (d && Array.isArray(d.watch)) state.watch = d.watch;
        else if (d && d.item && typeof d.item === 'object') state.watch = asArray(state.watch).concat([d.item]);
        refreshState().then(function () { renderList(); });
      });
    }));
    addBtnRow.appendChild(btn('Refresh', 'zl-btn is-sm', function () { refreshState().then(renderList); }));
    wrap.appendChild(addBtnRow);
    wrap.appendChild(status);
    var listHost = el('div', 'zl-watch-list');
    wrap.appendChild(listHost);
    function renderList() {
      listHost.textContent = '';
      var items = watchItems();
      if (!items.length) { listHost.appendChild(el('p', 'zl-form-status', 'No watched topics yet. Add one above.')); return; }
      items.forEach(function (w) {
        var item = el('div', 'zl-watch-item');
        var head = el('div', 'zl-watch-head');
        head.appendChild(el('b', '', safeText(w.topic || w.title || 'Topic', 80)));
        if (w.url) head.appendChild(el('span', 'zl-watch-url', safeText(w.url, 80)));
        item.appendChild(head);
        var briefHost = el('div', 'zl-watch-brief');
        function showBrief(b) {
          briefHost.textContent = '';
          var text = safeText(b.brief || b.text || b.summary || '', 1000);
          if (!text) { briefHost.appendChild(el('p', 'zl-form-status', 'No brief came back for this topic yet.')); return; }
          briefHost.appendChild(el('p', 'zl-card-text', text));
          var srcItems = asArray(b.items).slice(0, 4);
          if (srcItems.length) {
            var ul = el('ul', 'zl-plain-list');
            srcItems.forEach(function (it) {
              var t = typeof it === 'string' ? it : safeText(it && (it.title || it.text || it.name) || '', 140);
              if (t) ul.appendChild(el('li', '', t));
            });
            briefHost.appendChild(ul);
          }
          var brow = el('div', 'zl-actions-row');
          brow.appendChild(btn('Quiz me on today\'s brief', 'zl-btn is-sm is-primary', function () {
            var bTopic = safeText(b.topic || w.topic || w.title || 'this topic', 60);
            modal.close();
            ask('Quiz me on today\'s brief about ' + bTopic + ': ' + text.slice(0, 320));
          }));
          briefHost.appendChild(brow);
        }
        if (w.brief) showBrief({ brief: w.brief, topic: w.topic, items: w.items || [] });
        var row = el('div', 'zl-actions-row');
        row.appendChild(btn('60-second brief', 'zl-btn is-sm', function (ev, b) {
          markBusy(b, true, 'Fetching...');
          api('topic_watch_brief', { id: w.id, topic: w.topic, url: w.url }).then(function (d) {
            markBusy(b, false);
            if (!d || d.ok === false) { briefHost.textContent = ''; briefHost.appendChild(el('p', 'zl-form-status', errText(d, 'Could not build a brief yet.'))); return; }
            showBrief(d);
            try {
              if (typeof w.id !== 'undefined') {
                asArray(state.watch).forEach(function (x) { if (x && String(x.id) === String(w.id)) { x.brief = d.brief || ''; x.items = d.items || []; } });
              }
            } catch (e) {}
            refreshState();
          });
        }));
        if (w.id !== undefined) {
          row.appendChild(btn('Remove', 'zl-link-btn', function () {
            api('topic_watch_delete', { id: w.id }).then(function () { refreshState().then(renderList); });
          }));
        }
        item.appendChild(row);
        item.appendChild(briefHost);
        listHost.appendChild(item);
      });
    }
    renderList();
    var modal = openModal({ title: 'Topic Watch', kicker: 'A 60-second brief', body: wrap, wide: true });
  }

  /* -- Margin notes panel --------------------------------------------- */
  function openMarginsModal() {
    closePopover();
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Select text in any reply and choose More > Margin note to add one. Matches get underlined in replies.'));
    var status = el('p', 'zl-form-status', '');
    var listHost = el('div', 'zl-margin-list');
    function renderList() {
      listHost.textContent = '';
      var margins = Array.isArray(state.margins) ? state.margins : [];
      if (!margins.length) { listHost.appendChild(el('p', 'zl-form-status', 'No margin notes yet.')); return; }
      margins.forEach(function (m, i) {
        if (!m || typeof m !== 'object') return;
        var item = el('div', 'zl-margin-item');
        var quote = safeText(m.quote || m.text || '', 240);
        if (quote) item.appendChild(el('p', 'zl-margin-quote', '"' + quote + '"'));
        item.appendChild(el('p', 'zl-margin-text', safeText(m.note || '', 300)));
        var row = el('div', 'zl-actions-row');
        if (m.id !== undefined) {
          row.appendChild(btn('Delete', 'zl-link-btn', function () {
            api('margin_delete', { id: m.id }).then(function (d) {
              if (d && d.ok === false) { status.textContent = errText(d, 'Could not delete that note.'); return; }
              state.margins = asArray(state.margins).filter(function (x) { return x && x.id !== m.id; });
              renderList();
              refreshState();
            });
          }));
        }
        item.appendChild(row);
        listHost.appendChild(item);
      });
    }
    renderList();
    var row = el('div', 'zl-actions-row');
    row.appendChild(btn('Refresh list', 'zl-btn is-sm', function () {
      api('margin_list', {}).then(function (d) {
        if (d && Array.isArray(d.margins)) { state.margins = d.margins; renderList(); applyMarginHighlights(); }
        else refreshState().then(renderList);
      });
      refreshState().then(renderList);
    }));
    row.appendChild(btn('Close', 'zl-btn is-sm', function () { modal.close(); }));
    wrap.appendChild(listHost);
    wrap.appendChild(row);
    wrap.appendChild(status);
    var modal = openModal({ title: 'Margin notes', kicker: 'Clips from your replies', body: wrap, wide: true });
  }

  /* -- Look how far --------------------------------------------------- */
  function sideText(v) {
    if (!v) return { text: '', at: '' };
    if (typeof v === 'string') return { text: safeText(v, 400), at: '' };
    return { text: safeText(v.text || v.quote || v.content || '', 400), at: proofDateLabel(v) };
  }
  function openLookback(topic, row) {
    closePopover();
    if (!topic && row) topic = plain(rowText(row)).slice(0, 80);
    var wrap = el('div', 'zl-form');
    wrap.appendChild(el('p', 'zl-card-text', 'Looking back...'));
    var modal = openModal({ title: 'Look how far', kicker: 'Then and now', body: wrap, wide: true });
    api('lookback', { topic: topic || '' }).then(function (d) {
      if (modalCtx !== modal) return;
      wrap.textContent = '';
      var data = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
      var before = sideText(data.before);
      var after = sideText(data.after);
      if (!before.text && !after.text) {
        wrap.appendChild(el('p', 'zl-card-text', safeText(data.message || 'Not enough history yet. After a few attempts, this card shows your earliest explanation beside your latest one.', 300)));
        var cr = el('div', 'zl-actions-row');
        cr.appendChild(btn('Close', 'zl-btn', function () { modal.close(); }));
        wrap.appendChild(cr);
        return;
      }
      var two = el('div', 'zl-two-col zl-lookback');
      var colA = el('div', 'zl-two-lane');
      colA.appendChild(el('span', 'zl-kicker', 'Then' + (before.at ? ' - ' + before.at : '')));
      colA.appendChild(el('span', 'zl-lane-text', before.text || 'No earlier attempt recorded.'));
      var colB = el('div', 'zl-two-lane is-model');
      colB.appendChild(el('span', 'zl-kicker', 'Now' + (after.at ? ' - ' + after.at : '')));
      colB.appendChild(el('span', 'zl-lane-text', after.text || 'No recent explanation yet.'));
      two.appendChild(colA); two.appendChild(colB);
      wrap.appendChild(two);
      var changed = listLabels(data.changed, 8);
      if (changed.length) {
        var cb = el('div', 'zl-subblock');
        cb.appendChild(el('div', 'zl-label', 'What changed'));
        var ul = el('ul', 'zl-plain-list');
        changed.forEach(function (c) { ul.appendChild(el('li', '', c)); });
        cb.appendChild(ul);
        wrap.appendChild(cb);
      }
      if (data.message) wrap.appendChild(el('p', 'zl-card-text zl-meta', safeText(data.message, 280)));
      var r = el('div', 'zl-actions-row');
      r.appendChild(btn('Close', 'zl-btn', function () { modal.close(); }));
      wrap.appendChild(r);
    });
  }

  /* -- Hash routes ---------------------------------------------------- */
  function handleHash() {
    var h = '';
    try { h = String(location.hash || ''); } catch (e) { return; }
    if (h.indexOf('#zl-swap=') === 0) {
      if (ui.swapShown === h) return;
      ui.swapShown = h;
      var code = '';
      try { code = decodeURIComponent(h.slice(9)); } catch (e) { code = h.slice(9); }
      setTimeout(function () { openSwapModal(code); }, 0);
    } else if (h.indexOf('#zl-postcard=') === 0) {
      var enc = h.slice(13);
      if (ui.postcardShown === enc) return;
      ui.postcardShown = enc;
      setTimeout(function () { openPostcardFromHash(enc); }, 0);
    } else {
      ui.swapShown = '';
      ui.postcardShown = '';
    }
  }

  /* -- Reply wrapper, observers and boot ------------------------------ */
  function installReplyWrap() {
    try {
      if (typeof window.addAssistant === 'function' && !window.addAssistant.__zlWrapped) {
        var orig = window.addAssistant;
        var wrapped = function () {
          var args = Array.prototype.slice.call(arguments);
          var th = thread();
          var before = th ? th.lastElementChild : null;
          var res = orig.apply(this, arguments);
          var after = th ? th.lastElementChild : null;
          if (after && after !== before && after.classList && after.classList.contains('msg')) {
            var opts = (args.length > 6 && args[6] && typeof args[6] === 'object') ? args[6] : {};
            try { mountReply(after, opts, !opts.history); } catch (e) {}
            try { renderSession(); applyMarginHighlights(); } catch (e) {}
          }
          return res;
        };
        wrapped.__zlWrapped = true;
        try { Object.defineProperty(wrapped, '__zlOrig', { value: orig }); } catch (e) { wrapped.__zlOrig = orig; }
        window.addAssistant = wrapped;
        return true;
      }
    } catch (e) {}
    return false;
  }
  function resetLocalUi() {
    if (ui.roughInterval) { try { clearInterval(ui.roughInterval); } catch (e) {} ui.roughInterval = 0; }
    ui.block = null; ui.blockIndex = 0; ui.threeEdit = false; ui.threeDismissed = false;
    ui.roughKey = ''; ui.roughChoice = ''; ui.roughFollowup = ''; ui.roughReframe = ''; ui.roughDismissedKey = '';
    ui.checkinSkipped = false; ui.callDue = null; ui.callDismissed = false;
    ui.parkedDismissed = false; ui.recallDone = false; ui.swapInvites = {};
    var cc = document.getElementById('zl-call-card'); if (cc && cc.parentNode) cc.parentNode.removeChild(cc);
  }
  function renderAll() {
    try { ensureComposerButtons(); } catch (e) {}
    try { updateComposerPill(); } catch (e) {}
    try { renderCallCard(); } catch (e) {}
    try { refreshMountedLessons(); } catch (e) {}
    try { applyMarginHighlights(); } catch (e) {}
  }
  function onPointerDown(ev) {
    if (!popoverEl) return;
    var t = ev && ev.target;
    if (t && popoverEl.contains(t)) return;
    /* Let the plus button's own click handler toggle its menu closed. */
    if (t && t.closest && t.closest('.zivo-upload-btn')) return;
    if (t && t.closest && t.closest('.zl-menu-anchor,.zl-tools-btn,.zl-mode-pill,.zl-chip-btn,.zl-primary-btn')) {
      /* anchor click will open or toggle its own menu right after */
    }
    closePopover();
  }
  function onGlobalKey(ev) {
    if (ev.key === 'Escape' && popoverEl) {
      closePopover();
      try { ev.preventDefault(); ev.stopPropagation(); ev.stopImmediatePropagation(); } catch (e) {}
    }
  }
  function installObservers() {
    try {
      if (typeof MutationObserver === 'undefined') return;
      var th = thread();
      if (!th) return;
      var pending = 0;
      var mo = new MutationObserver(function () {
        if (pending) return;
        pending = setTimeout(function () {
          pending = 0;
          scanThread(false);
        }, 30);
      });
      mo.observe(th, { childList: true });
      observers.push(mo);
    } catch (e) {}
  }
  var lastVisible = null;
  function tick() {
    try {
      var visible = isTutorPage();
      try { decorateUploadButton(); } catch (e) {}
      if (!document.getElementById('zl-composer-mode') || !document.getElementById('zl-tools-btn')) {
        ensureComposerButtons();
        updateComposerPill();
      } else if (lastVisible !== visible) {
        lastVisible = visible;
        renderCallCard();
      }
      var cur = sid();
      if (cur && cur !== lastSid) {
        lastSid = cur;
        resetLocalUi();
        setState({});
        renderAll();
        refreshState().then(function () { checkMondayStatus(); });
      }
      scanThread(false);
    } catch (e) {}
  }
  function boot() {
    try { styleCss(); } catch (e) {}
    try { installReplyWrap(); } catch (e) {}
    try { ensureComposerButtons(); updateComposerPill(); renderAll(); } catch (e) {}
    try { installObservers(); } catch (e) {}
    try {
      document.addEventListener('pointerdown', onPointerDown, true);
      document.addEventListener('keydown', onGlobalKey, true);
      document.addEventListener('zivo-upload-plus', function (ev) {
        try {
          var b = ev && ev.target;
          if (!b || !b.closest || !b.closest('.composer')) return;
          if (ev.preventDefault) ev.preventDefault();
          try { decorateUploadButton(); } catch (e) {}
          togglePlusMenu(b);
        } catch (e) {}
      });
      window.addEventListener('hashchange', function () { handleHash(); });
    } catch (e) {}
    try { handleHash(); } catch (e) {}
    var cur = sid();
    if (cur) {
      lastSid = cur;
      refreshState().then(function () { checkMondayStatus(); });
    }
    try {
      setInterval(tick, 1000);
    } catch (e) {}
    /* addAssistant normally exists already; retry briefly if scripts loaded out of order */
    var tries = 0;
    var t = setInterval(function () {
      tries += 1;
      if (installReplyWrap() || tries > 20) clearInterval(t);
    }, 400);
    try { scanThread(false); } catch (e) {}
  }

  ZL.api = api;
  ZL.refreshState = refreshState;
  ZL.sid = sid;
  ZL.onReply = onReply;
  ZL.onState = onState;
  ZL.toolbar = toolbar;
  ZL.lessonFor = lessonFor;
  ZL.lessonForRow = lessonForRow;
  ZL.ask = ask;
  ZL.speak = speak;
  ZL.stopSpeak = stopSpeak;
  ZL.toast = toast;
  ZL.el = el;
  ZL.btn = btn;
  ZL.esc = esc;
  ZL.uid = uid;
  ZL.plain = plain;
  ZL.openModal = openModal;
  ZL.closeModal = closeModal;
  ZL.closePopover = closePopover;
  ZL.recordSpeech = recordSpeech;
  ZL.openTeachback = openTeachback;
  ZL.showWhy = showWhy;
  ZL.MODES = MODES.slice();
  ZL.MODE_LABELS = Object.assign({}, MODE_LABELS);
  Object.defineProperty(ZL, 'state', {
    get: function () { return state; },
    set: function (v) { state = (v && typeof v === 'object') ? v : {}; },
    enumerable: true, configurable: true
  });
  Object.defineProperty(ZL, 'prefs', {
    get: function () { return prefs; },
    set: function (v) { prefs = (v && typeof v === 'object') ? v : {}; },
    enumerable: true, configurable: true
  });
  window.ZivoLearning = ZL;
  boot();
})();
