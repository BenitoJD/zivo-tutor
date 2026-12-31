/* Ask Zivo - the always-on MCQ coach chat rail for the standalone /mcq/ product.
   Reads the live open-question context from ZivoPrep.coachContext(), streams
   grounded replies from POST /api/prep/coach, and persists the thread locally. */
(function () {
  'use strict';
  if (window.ZivoMcqCoach && window.ZivoMcqCoach.__installed) return;

  var OPEN_KEY = 'zivo-mcq-coach';
  var STORE_KEY = 'zivo-mcq-coach-v2';
  var LEGACY_STORE_KEY = 'zivo-mcq-coach-v1';
  var MAX_STORE = 40;
  var MAX_THREADS = 40;
  var MAX_HISTORY = 10;
  var MAX_CHARS = 1500;
  var SEND_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M6 11l6-6 6 6"/></svg>';
  var STOP_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="1.5"/></svg>';
  var PHASES = {
    preparing: 'Preparing…',
    reading: 'Reading the question…',
    thinking: 'Thinking it through…',
    writing: 'Writing the answer…',
    grounded: 'Checking the official notes…'
  };

  var els = {};
  var state = {
    messages: [],
    pending: false,
    pendingMsg: null,
    abortCtrl: null,
    timer: 0,
    lastFailedText: '',
    stick: true,
    ctx: null,
    ctxSig: '',
    threadKey: '',
    placeholder: '',
    started: false
  };
  var voice = {
    live: null,
    stream: null,
    recorder: null,
    recorderStopping: false,
    chunks: [],
    blobBaseText: '',
    blobLang: 'en',
    baseText: '',
    busy: false,
    transcribing: false,
    sendAfter: false,
    noticeTimer: 0,
    seq: 0
  };

  function $(id) { return document.getElementById(id); }
  function mk(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function clearNode(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }
  function pad2(n) { n = Number(n) || 0; return (n < 10 ? '0' : '') + n; }
  function trimText(v) { return String(v === undefined || v === null ? '' : v).trim(); }

  // ── Storage ────────────────────────────────────────────────────────────
  // Every question owns its own chat thread, keyed by its catalog item id, so
  // the coach never carries one question's transcript into the next. Returning
  // to the same question restores its own history. The shelf keeps one desk
  // thread. Legacy single-thread messages are moved to the open question only.
  function threadKeyFor(c) {
    if (c && c.active) {
      var item = Number(c.item_id || 0);
      if (item > 0) return 'q:item:' + item;
      var sid = trimText(c.session_id);
      var ord = c.ord === undefined || c.ord === null ? '' : String(c.ord);
      if (sid) return 'q:' + sid + ':' + ord;
      return 'q:' + (trimText(c.label) || 'question');
    }
    return 'desk';
  }
  function sanitizeMessages(list) {
    var out = [];
    (Array.isArray(list) ? list : []).forEach(function (m) {
      if (!m || (m.role !== 'user' && m.role !== 'assistant')) return;
      var content = trimText(m.content);
      if (!content) return;
      var row = { role: m.role, content: content.slice(0, 6000) };
      if (m.role === 'user' && m.ctx) row.ctx = String(m.ctx).slice(0, 80);
      if (m.role === 'assistant') {
        row.fallback = !!m.fallback;
        row.stopped = !!m.stopped;
      }
      out.push(row);
    });
    return out.slice(-MAX_STORE);
  }
  function readStore() {
    var store = null;
    try { store = JSON.parse(localStorage.getItem(STORE_KEY) || 'null'); } catch (e) { store = null; }
    if (!store || typeof store !== 'object' || !store.threads || typeof store.threads !== 'object' || Array.isArray(store.threads)) {
      store = { v: 2, threads: {}, order: [] };
      try {
        var legacy = JSON.parse(localStorage.getItem(LEGACY_STORE_KEY) || 'null');
        var legacyRows = sanitizeMessages(legacy && legacy.messages);
        var ctx = readContext();
        if (legacyRows.length && ctx && ctx.active) {
          var legacyKey = threadKeyFor(ctx);
          store.threads[legacyKey] = { messages: legacyRows, updated: Date.now() };
          store.order = [legacyKey];
          try { localStorage.setItem(STORE_KEY, JSON.stringify(store)); } catch (e1) {}
        }
        try { if (localStorage.getItem(LEGACY_STORE_KEY) !== null) localStorage.removeItem(LEGACY_STORE_KEY); } catch (e2) {}
      } catch (e3) {}
    }
    if (!Array.isArray(store.order)) store.order = Object.keys(store.threads);
    return store;
  }
  function loadThread(key) {
    try {
      if (!key) return [];
      var store = readStore();
      var entry = store.threads ? store.threads[key] : null;
      return sanitizeMessages(entry && entry.messages);
    } catch (e) { return []; }
  }
  function saveStored() {
    try {
      var key = state.threadKey || threadKeyFor(state.ctx || readContext());
      if (!key) return;
      var list = [];
      state.messages.forEach(function (m) {
        if (!m || (m.role !== 'user' && m.role !== 'assistant')) return;
        if (m.pending || m.error || !trimText(m.content)) return;
        var row = { role: m.role, content: String(m.content).slice(0, 6000) };
        if (m.role === 'user' && m.ctx) row.ctx = String(m.ctx).slice(0, 80);
        if (m.role === 'assistant') { row.fallback = !!m.fallback; row.stopped = !!m.stopped; }
        list.push(row);
      });
      var store = readStore();
      var order = Array.isArray(store.order) ? store.order.slice() : [];
      if (list.length) {
        store.threads[key] = { messages: list.slice(-MAX_STORE), updated: Date.now() };
        order = order.filter(function (k) { return k !== key; });
        order.push(key);
      } else {
        delete store.threads[key];
        order = order.filter(function (k) { return k !== key; });
      }
      while (order.length > MAX_THREADS) {
        var stale = order.shift();
        if (stale && stale !== key) delete store.threads[stale];
      }
      store.v = 2;
      store.order = order;
      localStorage.setItem(STORE_KEY, JSON.stringify(store));
    } catch (e) {}
  }

  // ── Context from the practice room ─────────────────────────────────────
  function readContext() {
    try {
      if (window.ZivoPrep && typeof window.ZivoPrep.coachContext === 'function') {
        var c = window.ZivoPrep.coachContext();
        if (c && typeof c === 'object') return c;
      }
    } catch (e) {}
    return { active: false, label: 'Practice shelf', room_open: false };
  }
  function ctxSignature(c) {
    return [c.active ? '1' : '0', c.session_id || '', c.ord === undefined ? '' : c.ord,
      c.item_id || 0, c.solved ? '1' : '0', c.correct === null || c.correct === undefined ? '' : (c.correct ? '1' : '0'),
      c.label || ''].join('|');
  }
  function contextUi(c) {
    if (c.active) {
      var qno = c.qno || pad2(Number(c.ord || 0) + 1);
      var topic = c.topic || 'Practice';
      var tag = 'Unanswered', cls = 'is-open', answered = !!c.solved;
      if (answered) {
        if (c.correct) { tag = 'Correct'; cls = 'is-correct'; }
        else { tag = 'Review'; cls = 'is-review'; }
      }
      return {
        text: 'Grounded in Q.' + qno + ' · ' + topic,
        tag: tag, cls: cls, idle: false, answered: answered,
        placeholder: 'Ask about Q.' + qno + ' or any option'
      };
    }
    var label = trimText(c.label) || 'Practice shelf';
    if (label === 'Practice shelf') {
      return { text: 'Ask about the shelf or how this desk works', tag: '', cls: '', idle: true, answered: false,
        placeholder: 'Ask me about exams or this desk' };
    }
    return { text: 'Ask about ' + label + ' or how this desk works', tag: '', cls: '', idle: true, answered: false,
      placeholder: 'Ask me about exams or this desk' };
  }
  function welcomeCopy(c) {
    if (c && c.active) {
      return {
        titleHtml: 'Ask anything about <em>this question.</em>',
        text: 'I can see the stem, every option, the correct answer and the full answer notes. Ask for a hint, compare two options, or go deeper on the idea.',
        noteHtml: 'Grounded in the open question <span>·</span> You choose when to reveal the answer'
      };
    }
    return {
      titleHtml: 'Ask me anything about <em>your prep.</em>',
      text: 'Pick an exam, subject or topic and I will help you choose. Once a question is open I can see its stem, every option, the correct answer and the full notes, so ask me anything about it.',
      noteHtml: 'Exams, topics, study plans or how this desk works <span>·</span> Ask whenever you like'
    };
  }
  function applyWelcomeCopy(c) {
    var copy = welcomeCopy(c);
    var title = document.querySelector('[data-coach-welcome-title]');
    var text = document.querySelector('[data-coach-welcome-text]');
    var note = document.querySelector('[data-coach-welcome-note]');
    if (title) title.innerHTML = copy.titleHtml;
    if (text) text.textContent = copy.text;
    if (note) note.innerHTML = copy.noteHtml;
  }
  function starterPrompts(c) {
    if (c && c.active) {
      if (c.solved) {
        return c.correct
          ? ['Why is this the right answer?', 'Explain the other options', 'Give me a memory hook', 'What is the takeaway?']
          : ['Why was my answer wrong?', 'Explain the correct option', 'Give me a memory hook', 'What should I remember?'];
      }
      return ['Give me a hint', 'Explain this question', 'Compare two options', 'What is the answer?'];
    }
    return ['Which exam should I start with?', 'How does no-repeat practice work?', 'What can you help me with?', 'Give me a 15-minute study plan'];
  }
  function applyContextUi(c) {
    var ui = contextUi(c);
    if (els.ctxText) els.ctxText.textContent = ui.text;
    if (els.ctxTag) {
      els.ctxTag.textContent = ui.tag;
      els.ctxTag.className = 'coach-context-tag' + (ui.cls ? ' ' + ui.cls : '');
      els.ctxTag.hidden = !ui.tag;
    }
    if (els.ctx) {
      els.ctx.classList.toggle('is-idle', !!ui.idle);
      els.ctx.classList.toggle('is-answered', !!ui.answered);
    }
    if (els.input) {
      state.placeholder = ui.placeholder;
      if (!coachVoiceActive()) els.input.placeholder = ui.placeholder;
    }
    applyWelcomeCopy(c);
    renderStarterAreas();
  }
  function freezePendingForSwitch() {
    clearRequestTimer();
    var ctrl = state.abortCtrl;
    state.abortCtrl = null;
    if (ctrl) { try { ctrl.abort(); } catch (e) {} }
    var msg = state.pendingMsg;
    if (msg) {
      if (msg._raf) { try { cancelAnimationFrame(msg._raf); } catch (e) {} msg._raf = 0; }
      var partial = trimText(msg.content);
      msg.pending = false;
      msg.fallback = false;
      delete msg._row;
      delete msg._body;
      delete msg._raf;
      if (partial) {
        msg.stopped = true;
        if (state.messages.indexOf(msg) < 0) state.messages.push(msg);
      }
    }
    state.pending = false;
    state.pendingMsg = null;
    state.lastFailedText = '';
  }
  function switchThread(prevKey, nextKey) {
    cancelCoachVoice();
    if (state.pending || state.pendingMsg || state.abortCtrl) freezePendingForSwitch();
    if (prevKey) saveStored();
    state.threadKey = nextKey;
    state.messages = loadThread(nextKey);
    state.pending = false;
    state.pendingMsg = null;
    state.lastFailedText = '';
    state.stick = true;
    if (els.input) { els.input.value = ''; autoGrow(); }
    renderThread();
    updateComposer();
    scrollBottom(true);
  }
  function syncContext(force) {
    var c = readContext();
    var sig = ctxSignature(c);
    if (!force && sig === state.ctxSig) return;
    var nextKey = threadKeyFor(c);
    state.ctx = c;
    state.ctxSig = sig;
    if (state.threadKey && nextKey !== state.threadKey) {
      switchThread(state.threadKey, nextKey);
    } else if (!state.threadKey) {
      state.threadKey = nextKey;
    }
    applyContextUi(c);
  }

  // ── Markdown (safe DOM subset) ─────────────────────────────────────────
  function appendInline(text, parent) {
    var parts = String(text || '').split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\n]+\*)/g);
    parts.forEach(function (part) {
      if (!part) return;
      if (part.length > 4 && part.slice(0, 2) === '**' && part.slice(-2) === '**') {
        var strong = document.createElement('strong');
        strong.textContent = part.slice(2, -2);
        parent.appendChild(strong);
      } else if (part.length > 2 && part.charAt(0) === '`' && part.charAt(part.length - 1) === '`') {
        var code = document.createElement('code');
        code.textContent = part.slice(1, -1);
        parent.appendChild(code);
      } else if (part.length > 2 && part.charAt(0) === '*' && part.charAt(part.length - 1) === '*' && part.slice(0, 2) !== '**') {
        var em = document.createElement('em');
        em.textContent = part.slice(1, -1);
        parent.appendChild(em);
      } else {
        parent.appendChild(document.createTextNode(part));
      }
    });
  }
  function renderMarkdown(text, container) {
    clearNode(container);
    var lines = String(text || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
    var paragraph = [];
    function flush() {
      if (!paragraph.length) return;
      var p = document.createElement('p');
      paragraph.forEach(function (line, i) {
        if (i) p.appendChild(document.createElement('br'));
        appendInline(line, p);
      });
      container.appendChild(p);
      paragraph = [];
    }
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      var trimmed = line.trim();
      if (trimmed.slice(0, 3) === '```') {
        flush();
        var codeLines = [];
        i += 1;
        while (i < lines.length && lines[i].trim().slice(0, 3) !== '```') { codeLines.push(lines[i]); i += 1; }
        if (i < lines.length) i += 1;
        var pre = document.createElement('pre');
        var code = document.createElement('code');
        code.textContent = codeLines.join('\n');
        pre.appendChild(code);
        container.appendChild(pre);
        continue;
      }
      if (!trimmed) { flush(); i += 1; continue; }
      if (/^[-*•]\s+/.test(trimmed)) {
        flush();
        var ul = document.createElement('ul');
        while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
          var li = document.createElement('li');
          appendInline(lines[i].trim().replace(/^[-*•]\s+/, ''), li);
          ul.appendChild(li);
          i += 1;
        }
        container.appendChild(ul);
        continue;
      }
      if (/^\d+[.)]\s+/.test(trimmed)) {
        flush();
        var ol = document.createElement('ol');
        while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
          var li2 = document.createElement('li');
          appendInline(lines[i].trim().replace(/^\d+[.)]\s+/, ''), li2);
          ol.appendChild(li2);
          i += 1;
        }
        container.appendChild(ol);
        continue;
      }
      if (/^#{1,6}\s+/.test(trimmed)) {
        flush();
        var hp = document.createElement('p');
        var hs = document.createElement('strong');
        appendInline(trimmed.replace(/^#{1,6}\s+/, ''), hs);
        hp.appendChild(hs);
        container.appendChild(hp);
        i += 1;
        continue;
      }
      if (/^>\s?/.test(trimmed)) trimmed = trimmed.replace(/^>\s?/, '');
      paragraph.push(trimmed);
      i += 1;
    }
    flush();
  }

  // ── Message markup ─────────────────────────────────────────────────────
  function phaseTyping(msg) {
    var wrap = mk('div', 'coach-typing');
    var dots = mk('span', 'coach-dots');
    dots.setAttribute('aria-hidden', 'true');
    dots.appendChild(mk('i', '')); dots.appendChild(mk('i', '')); dots.appendChild(mk('i', ''));
    wrap.appendChild(dots);
    wrap.appendChild(mk('span', '', msg.phase || 'Thinking it through…'));
    wrap.setAttribute('data-coach-phase', '1');
    return wrap;
  }
  function noticeEl(message, opts) {
    opts = opts || {};
    var box = mk('div', 'coach-notice');
    box.appendChild(mk('p', '', message));
    var actions = mk('div', 'coach-notice-actions');
    if (opts.signIn) {
      var a = document.createElement('a');
      a.className = 'coach-notice-btn is-primary';
      a.href = '/login?next=%2Fmcq%2F';
      a.textContent = 'Sign in to keep asking';
      actions.appendChild(a);
    }
    if (opts.retry) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'coach-notice-btn' + (opts.signIn ? '' : ' is-primary');
      b.textContent = 'Try again';
      b.addEventListener('click', retryLast);
      actions.appendChild(b);
    }
    if (actions.childNodes.length) box.appendChild(actions);
    return box;
  }
  function createMessageEl(msg, idx) {
    var isUser = msg.role === 'user';
    var row = document.createElement('div');
    row.className = 'coach-msg ' + (isUser ? 'is-user' : 'is-bot');
    if (idx !== undefined && idx !== null) row.dataset.msgIndex = String(idx);
    if (isUser) {
      if (msg.ctx) row.appendChild(mk('span', 'coach-msg-ctx', msg.ctx));
      row.appendChild(mk('div', 'coach-bubble', msg.content));
      return row;
    }
    var head = mk('div', 'coach-bot-head');
    var mark = mk('span', 'coach-bot-mark');
    mark.innerHTML = 'zivo<i>.</i>';
    head.appendChild(mark);
    if (msg.fallback) head.appendChild(mk('span', 'coach-bot-tag is-grounded', 'Grounded notes'));
    if (msg.stopped) head.appendChild(mk('span', 'coach-bot-tag is-stop', 'Stopped'));
    if (!msg.pending && !msg.error && msg.content) {
      var copy = document.createElement('button');
      copy.type = 'button';
      copy.className = 'coach-copy';
      copy.textContent = 'Copy';
      copy.setAttribute('aria-label', 'Copy this answer');
      copy.addEventListener('click', function () {
        var text = String(msg.content || '');
        function done() {
          copy.textContent = 'Copied';
          setTimeout(function () { if (copy.parentNode) copy.textContent = 'Copy'; }, 1400);
        }
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done, function () {});
          } else {
            var ta = document.createElement('textarea');
            ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
            document.body.appendChild(ta); ta.select();
            try { document.execCommand('copy'); done(); } catch (e) {}
            document.body.removeChild(ta);
          }
        } catch (e) {}
      });
      head.appendChild(copy);
    }
    row.appendChild(head);
    if (msg.pending && !msg.content) {
      row.appendChild(phaseTyping(msg));
    } else {
      if (msg.content) {
        var body = mk('div', 'coach-bot-body');
        renderMarkdown(msg.content, body);
        row.appendChild(body);
      }
      if (msg.pending) row.appendChild(phaseTyping(msg));
      if (msg.error) {
        row.appendChild(noticeEl(msg.error, {
          retry: msg.errorRetry !== false && !!state.lastFailedText,
          signIn: !!msg.errorSignIn
        }));
      }
    }
    return row;
  }
  function buildWelcome() {
    var wrap = mk('div', 'coach-welcome');
    wrap.id = 'coachWelcome';
    wrap.appendChild(mk('span', 'coach-eyebrow', 'Your practice coach'));
    var copy = welcomeCopy(state.ctx || readContext());
    var h2 = document.createElement('h2');
    h2.setAttribute('data-coach-welcome-title', '1');
    h2.innerHTML = copy.titleHtml;
    wrap.appendChild(h2);
    var text = mk('p', 'coach-welcome-text', copy.text);
    text.setAttribute('data-coach-welcome-text', '1');
    wrap.appendChild(text);
    var starters = mk('div', 'coach-starters');
    starters.id = 'coachStarters';
    wrap.appendChild(starters);
    var note = mk('p', 'coach-welcome-note');
    note.setAttribute('data-coach-welcome-note', '1');
    note.innerHTML = copy.noteHtml;
    wrap.appendChild(note);
    return wrap;
  }
  function chip(text) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'coach-chip';
    b.textContent = text;
    b.disabled = !!state.pending;
    b.addEventListener('click', function () { sendMessage(text); });
    return b;
  }
  function renderStarterAreas() {
    var prompts = starterPrompts(state.ctx || readContext());
    var welcome = $('coachStarters');
    if (welcome) {
      clearNode(welcome);
      prompts.forEach(function (p) { welcome.appendChild(chip(p)); });
    }
    if (els.suggest) {
      clearNode(els.suggest);
      prompts.forEach(function (p) { els.suggest.appendChild(chip(p)); });
      els.suggest.hidden = state.messages.length === 0;
    }
  }
  function renderThread() {
    if (!els.thread) return;
    clearNode(els.thread);
    if (!state.messages.length) {
      els.thread.appendChild(buildWelcome());
      renderStarterAreas();
      if (els.suggest) els.suggest.hidden = true;
      return;
    }
    state.messages.forEach(function (m, i) {
      var row = createMessageEl(m, i);
      if (m === state.pendingMsg) m._row = row;
      els.thread.appendChild(row);
    });
    if (state.pendingMsg && state.pendingMsg._row && !state.pendingMsg._row.parentNode) {
      els.thread.appendChild(state.pendingMsg._row);
    }
    renderStarterAreas();
    if (els.suggest) els.suggest.hidden = false;
  }

  // ── Scroll + composer ─────────────────────────────────────────────────
  function scrollBottom(force) {
    if (!els.thread) return;
    if (force) state.stick = true;
    if (!state.messages.length) {
      if (force) els.thread.scrollTop = 0;
      return;
    }
    if (state.stick) els.thread.scrollTop = els.thread.scrollHeight;
  }
  function autoGrow() {
    if (!els.input) return;
    els.input.style.height = 'auto';
    var natural = els.input.scrollHeight;
    var h = Math.min(132, Math.max(24, natural));
    els.input.style.height = h + 'px';
    els.input.style.overflowY = natural > 132 ? 'auto' : 'hidden';
  }
  function updateComposer() {
    if (!els.send || !els.input) return;
    var voiceOn = !state.pending && coachVoiceActive();
    if (state.pending) {
      els.send.disabled = false;
      els.send.classList.add('is-stop');
      els.send.innerHTML = STOP_SVG;
      els.send.setAttribute('aria-label', 'Stop reply');
      els.send.title = 'Stop reply';
    } else if (voiceOn) {
      els.send.classList.remove('is-stop');
      els.send.innerHTML = SEND_SVG;
      els.send.disabled = false;
      els.send.setAttribute('aria-label', 'Finish dictation and send');
      els.send.title = 'Finish dictation and send';
    } else {
      els.send.classList.remove('is-stop');
      els.send.innerHTML = SEND_SVG;
      var empty = !trimText(els.input.value);
      els.send.disabled = empty;
      els.send.setAttribute('aria-label', 'Send message');
      els.send.title = 'Send message';
    }
    if (els.mic) els.mic.disabled = !!state.pending || !!voice.busy || !!voice.transcribing;
  }

  // ── On-device voice dictation (TinyASR in the browser tab) ────────────
  // Audio stays in this browser: live PCM streams into ZivoTinyASR's worker
  // and lands in the coach composer as text. A MediaRecorder blob is kept as
  // a local fallback when live streaming is unavailable.
  function trimSpeech(v) {
    return String(v === undefined || v === null ? '' : v).replace(/\s+/g, ' ').trim();
  }
  function joinSpeechText(base, addition) {
    var b = String(base === undefined || base === null ? '' : base);
    var t = trimSpeech(addition);
    if (!t) return b;
    if (!b.trim()) return t;
    return b.replace(/\s+$/, '') + ' ' + t;
  }
  function fmtVoiceElapsed(ms) {
    var total = Math.max(0, Math.round(Number(ms || 0) / 1000));
    var m = Math.floor(total / 60);
    var s = total % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }
  function voiceLang() {
    var raw = 'en';
    try { raw = document.documentElement.lang || 'en'; } catch (e) {}
    try {
      if (window.ZivoTinyASR && typeof ZivoTinyASR.languageCode === 'function') {
        return ZivoTinyASR.languageCode(raw);
      }
    } catch (e) {}
    return 'en';
  }
  function coachVoiceActive() {
    return !!(voice.live || voice.busy || voice.transcribing || voice.sendAfter ||
      (voice.recorder && voice.recorder.state !== 'inactive'));
  }
  function combinedLiveVoiceText(live) {
    var committed = trimSpeech(live && live.lastCommitted);
    var tentative = trimSpeech(live && live.lastTentative);
    return committed + (committed && tentative ? ' ' : '') + tentative;
  }
  function setCoachMicStatus(show, label, timeText, tone) {
    if (voice.noticeTimer) { clearTimeout(voice.noticeTimer); voice.noticeTimer = 0; }
    if (els.keyhint) els.keyhint.hidden = !!show;
    var bar = els.micStatus;
    if (!bar) return;
    bar.hidden = !show;
    bar.classList.toggle('is-notice', tone === 'notice');
    if (!show) return;
    if (label !== undefined && label !== null) {
      var lab = els.micLabel || bar.querySelector('.coach-mic-live-label');
      if (lab) lab.textContent = String(label);
    }
    if (timeText !== undefined && timeText !== null) {
      var tm = els.micTime || bar.querySelector('.coach-mic-live-time');
      if (tm) tm.textContent = String(timeText);
    }
  }
  function coachVoiceNotice(message, ms) {
    setCoachMicStatus(true, message, '', 'notice');
    voice.noticeTimer = setTimeout(function () {
      voice.noticeTimer = 0;
      if (!coachVoiceActive()) setCoachMicStatus(false);
    }, ms || 3600);
  }
  function setCoachMicUi(mode) {
    var btn = els.mic;
    var listening = mode === 'listening';
    var transcribing = mode === 'transcribing';
    if (btn) {
      btn.setAttribute('aria-pressed', listening ? 'true' : 'false');
      btn.classList.toggle('is-busy', transcribing);
      btn.setAttribute('aria-label', listening ? 'Stop dictation' : (transcribing ? 'Transcribing speech' : 'Speak your question'));
      btn.title = listening ? 'Listening on this device. Tap to finish.' : 'Tap to speak and stream words into the box';
    }
    if (els.form) {
      els.form.classList.toggle('is-dictating', listening);
      els.form.classList.toggle('is-transcribing', transcribing);
    }
    if (els.input) {
      els.input.readOnly = listening || transcribing;
      if (listening) els.input.placeholder = 'Listening on this device…';
      else if (transcribing) els.input.placeholder = 'Turning speech into text…';
      else els.input.placeholder = state.placeholder || contextUi(state.ctx || readContext()).placeholder;
    }
    updateComposer();
  }
  function applyCoachText(value, moveCaret) {
    if (!els.input) return;
    els.input.value = String(value === undefined || value === null ? '' : value);
    try { els.input.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    try { autoGrow(); } catch (e) {}
    try { updateComposer(); } catch (e) {}
    if (moveCaret) {
      try { els.input.focus({ preventScroll: true }); } catch (e) { try { els.input.focus(); } catch (e2) {} }
      try { els.input.setSelectionRange(els.input.value.length, els.input.value.length); } catch (e) {}
    }
  }
  function submitCoachInput() {
    if (!els.form) return;
    if (els.form.requestSubmit) els.form.requestSubmit();
    else els.form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  }
  function createVoiceAudioContext() {
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      var ac;
      try { ac = new AC({ sampleRate: 16000 }); } catch (e) { ac = new AC(); }
      if (ac && ac.state === 'suspended') {
        try { var p = ac.resume(); if (p && p.catch) p.catch(function () {}); } catch (e) {}
      }
      return ac;
    } catch (e) { return null; }
  }
  function cleanupVoiceAudio(live) {
    if (!live) return;
    try { if (live.proc) { live.proc.onaudioprocess = null; live.proc.disconnect(); } } catch (e) {}
    try { if (live.source) live.source.disconnect(); } catch (e) {}
    try { if (live.sink) live.sink.disconnect(); } catch (e) {}
    try { if (live.ctx && live.ctx.close) live.ctx.close(); } catch (e) {}
    live.proc = null; live.source = null; live.sink = null; live.ctx = null;
  }
  function resampleVoicePcm(pcm, rate) {
    var Z = window.ZivoTinyASR;
    if (Z && typeof Z.resampleTo16k === 'function') {
      try { return Z.resampleTo16k(pcm, rate); } catch (e) {}
    }
    if (!rate || rate === 16000) return pcm;
    var ratio = rate / 16000;
    var outLen = Math.floor(pcm.length / ratio);
    if (outLen <= 0) return new Float32Array(0);
    var out = new Float32Array(outLen);
    if (ratio > 1) {
      for (var i = 0; i < outLen; i++) {
        var start = Math.floor(i * ratio);
        var end = Math.min(pcm.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
        var sum = 0;
        for (var j = start; j < end; j++) sum += pcm[j];
        out[i] = sum / Math.max(1, end - start);
      }
    } else {
      for (var k = 0; k < outLen; k++) {
        var pos = k * ratio;
        var i0 = Math.floor(pos);
        var frac = pos - i0;
        var a = pcm[i0];
        var b = i0 + 1 < pcm.length ? pcm[i0 + 1] : a;
        out[k] = a + (b - a) * frac;
      }
    }
    return out;
  }
  function pumpVoiceBlocks(live) {
    if (!live || voice.live !== live) return;
    var session = live.session;
    if (!session || session.closed || session._ended) return;
    if (!live.blocks.length) return;
    var blocks = live.blocks;
    live.blocks = [];
    var total = 0;
    for (var i = 0; i < blocks.length; i++) total += blocks[i].length;
    if (!total) return;
    var merged = new Float32Array(total);
    var offset = 0;
    for (var j = 0; j < blocks.length; j++) { merged.set(blocks[j], offset); offset += blocks[j].length; }
    var pcm = resampleVoicePcm(merged, live.rate || 16000);
    if (!pcm || !pcm.length) return;
    try { session.push(pcm); } catch (e) { live.failed = true; }
  }
  function makeVoiceBackupBlob(live) {
    var chunks = (live && live.backupChunks) || [];
    if (!chunks.length) return null;
    try { return new Blob(chunks, { type: (live && live.backupMime) || 'audio/webm' }); } catch (e) { return null; }
  }
  function stopVoiceBackupRecorder(live) {
    return new Promise(function (resolve) {
      var rec = live && live.backupRec;
      if (!rec || rec.state === 'inactive') { resolve(makeVoiceBackupBlob(live)); return; }
      var done = false;
      function finish() { if (done) return; done = true; resolve(makeVoiceBackupBlob(live)); }
      try { rec.onstop = finish; rec.stop(); } catch (e) { finish(); }
      setTimeout(finish, 1500);
    });
  }
  function stopCoachVoiceTracks() {
    try { if (voice.stream) voice.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    voice.stream = null;
  }
  function startCoachLiveRecording(stream, baseText, lang, ac) {
    var live = {
      stream: stream, ctx: ac, source: null, proc: null, sink: null, blocks: [], rate: 16000,
      timer: 0, startedAt: Date.now(), baseText: baseText, lang: lang, session: null, startPromise: null,
      lastCommitted: '', lastTentative: '', stopped: false, failed: false, finalizing: false,
      backupRec: null, backupChunks: [], backupMime: 'audio/webm'
    };
    voice.live = live;
    voice.baseText = baseText;
    setCoachMicUi('listening');
    setCoachMicStatus(true, 'Listening on this device', '0:00');
    try {
      if (stream && typeof window.MediaRecorder === 'function') {
        var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
        var mime = types.find(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t); }) || '';
        live.backupRec = mime ? new window.MediaRecorder(stream, { mimeType: mime }) : new window.MediaRecorder(stream);
        live.backupMime = live.backupRec.mimeType || mime || 'audio/webm';
        live.backupRec.ondataavailable = function (ev) { if (ev.data && ev.data.size) live.backupChunks.push(ev.data); };
        live.backupRec.start(250);
      }
    } catch (e) { live.backupRec = null; }
    try {
      if (ac && ac.createMediaStreamSource && stream) {
        live.rate = ac.sampleRate || 16000;
        live.source = ac.createMediaStreamSource(stream);
        if (ac.createScriptProcessor) {
          live.proc = ac.createScriptProcessor(4096, 1, 1);
          live.proc.onaudioprocess = function (ev) {
            if (voice.live !== live || live.stopped || live.finalizing) return;
            var ch = ev.inputBuffer.getChannelData(0);
            live.blocks.push(new Float32Array(ch));
          };
          live.sink = ac.createGain();
          live.sink.gain.value = 0;
          live.source.connect(live.proc);
          live.proc.connect(live.sink);
          live.sink.connect(ac.destination);
        }
      }
    } catch (e) { cleanupVoiceAudio(live); }
    var Z = window.ZivoTinyASR;
    try {
      live.startPromise = Z.startLive(lang, {
        onStatus: function (msg) {
          if (voice.live !== live || live.stopped || live.finalizing) return;
          if (!live.lastCommitted && !live.lastTentative) {
            setCoachMicStatus(true, msg || 'Listening on this device', fmtVoiceElapsed(Date.now() - live.startedAt));
          }
        },
        onProgress: function (p) {
          if (voice.live !== live || live.stopped || live.finalizing) return;
          if (live.lastCommitted || live.lastTentative) return;
          var msg = 'Preparing on-device speech model…';
          if (p && p.total) msg += ' ' + Math.round(Math.max(0, Math.min(1, p.loaded / p.total)) * 100) + '%';
          setCoachMicStatus(true, msg, fmtVoiceElapsed(Date.now() - live.startedAt));
        },
        onUpdate: function (st) {
          if (voice.live !== live || live.stopped || live.finalizing) return;
          live.lastCommitted = String((st && st.committed) || '');
          live.lastTentative = String((st && st.tentative) || '');
          applyCoachText(joinSpeechText(live.baseText, combinedLiveVoiceText(live)), false);
          setCoachMicStatus(true, 'Listening on this device', fmtVoiceElapsed(Date.now() - live.startedAt));
        },
        onError: function () {
          live.failed = true;
          if (voice.live === live && !live.stopped && !live.finalizing) {
            setCoachMicStatus(true, 'On-device stream paused. Tap the mic to finish.', fmtVoiceElapsed(Date.now() - live.startedAt));
          }
        }
      });
    } catch (e) {
      live.failed = true;
      live.startPromise = Promise.reject(e);
    }
    Promise.resolve(live.startPromise).then(function (session) {
      if (voice.live !== live || live.stopped || live.finalizing) return;
      live.session = session;
      pumpVoiceBlocks(live);
    }).catch(function () { live.failed = true; });
    live.timer = setInterval(function () {
      if (voice.live !== live || live.stopped || live.finalizing) return;
      pumpVoiceBlocks(live);
      setCoachMicStatus(true, null, fmtVoiceElapsed(Date.now() - live.startedAt));
    }, 180);
  }
  function finalizeCoachLive(live, finalText) {
    cleanupVoiceAudio(live);
    try { if (live.stream) live.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    if (voice.live === live) voice.live = null;
    if (voice.stream === live.stream) voice.stream = null;
    live.session = null;
    voice.busy = false;
    voice.transcribing = false;
    completeCoachDictation(live.baseText, finalText);
  }
  function stopCoachLiveRecording() {
    var live = voice.live;
    if (!live || live.stopped) return;
    var seq = voice.seq;
    live.stopped = true;
    live.finalizing = true;
    voice.busy = true;
    if (live.timer) { clearInterval(live.timer); live.timer = 0; }
    setCoachMicUi('transcribing');
    setCoachMicStatus(true, 'Finishing transcript…', fmtVoiceElapsed(Date.now() - live.startedAt));
    var backupPromise = stopVoiceBackupRecorder(live);
    var sessionPromise;
    if (live.session) {
      sessionPromise = Promise.resolve(live.session);
    } else if (live.startPromise) {
      sessionPromise = Promise.resolve(live.startPromise).then(function (s) { live.session = s; return s; }).catch(function () { return null; });
    } else {
      sessionPromise = Promise.resolve(null);
    }
    sessionPromise.then(function (session) {
      if (seq !== voice.seq) return '';
      if (session && !session.closed && !session._ended) {
        live.session = session;
        pumpVoiceBlocks(live);
        return session.finish().then(function (res) {
          return String((res && res.text) || '').trim();
        }).catch(function () { return ''; });
      }
      return '';
    }).then(function (finalText) {
      if (seq !== voice.seq) return '';
      var text = String(finalText || '').trim() || combinedLiveVoiceText(live);
      if (text) return text;
      return backupPromise.then(function (blob) {
        if (seq !== voice.seq) return '';
        if (!blob || !blob.size) return '';
        var Z = window.ZivoTinyASR;
        if (!Z || typeof Z.transcribeBlob !== 'function') return '';
        setCoachMicStatus(true, 'Transcribing on this device…', '');
        return Z.transcribeBlob(blob, live.lang).then(function (r) {
          return String((r && r.text) || '').trim();
        }).catch(function () { return ''; });
      });
    }).then(function (finalText) {
      if (seq !== voice.seq) return;
      finalizeCoachLive(live, finalText);
    }).catch(function () {
      if (seq !== voice.seq) return;
      finalizeCoachLive(live, combinedLiveVoiceText(live));
    });
  }
  function startCoachBlobRecording(stream, baseText, lang) {
    voice.blobBaseText = baseText;
    voice.blobLang = lang;
    voice.chunks = [];
    try {
      var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      var mime = types.find(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t); }) || '';
      var rec = mime ? new window.MediaRecorder(stream, { mimeType: mime }) : new window.MediaRecorder(stream);
      voice.recorder = rec;
      voice.recorderStopping = false;
      rec.ondataavailable = function (ev) { if (ev.data && ev.data.size) voice.chunks.push(ev.data); };
      rec.onstop = handleCoachBlobStop;
      rec.start(250);
      setCoachMicUi('listening');
      setCoachMicStatus(true, 'Listening on this device', '0:00');
    } catch (e) {
      stopCoachVoiceTracks();
      voice.recorder = null;
      voice.recorderStopping = false;
      voice.busy = false;
      setCoachMicUi('idle');
      setCoachMicStatus(false);
      coachVoiceNotice('Microphone unavailable: ' + ((e && e.message) || 'could not start recording'));
    }
  }
  function stopCoachBlobRecording() {
    var rec = voice.recorder;
    if (!rec || voice.recorderStopping || rec.state === 'inactive') return;
    voice.recorderStopping = true;
    voice.busy = true;
    setCoachMicUi('transcribing');
    setCoachMicStatus(true, 'Finishing transcript…', '');
    try { rec.stop(); } catch (e) { voice.recorderStopping = false; handleCoachBlobStop(); }
  }
  function handleCoachBlobStop() {
    var rec = voice.recorder;
    var chunks = voice.chunks.slice();
    var type = (rec && rec.mimeType) || 'audio/webm';
    var base = voice.blobBaseText;
    var lang = voice.blobLang || voiceLang();
    voice.recorder = null;
    voice.recorderStopping = false;
    voice.chunks = [];
    stopCoachVoiceTracks();
    voice.busy = false;
    var blob = null;
    try { blob = new Blob(chunks, { type: type }); } catch (e) { blob = null; }
    if (!blob || !blob.size) { completeCoachDictation(base, '', { error: 'I did not catch that. Try again.' }); return; }
    var Z = window.ZivoTinyASR;
    if (!Z || typeof Z.transcribeBlob !== 'function') {
      completeCoachDictation(base, '', { error: 'Voice transcription is not ready yet.' });
      return;
    }
    var seq = voice.seq;
    voice.transcribing = true;
    setCoachMicUi('transcribing');
    setCoachMicStatus(true, 'Transcribing on this device…', '');
    updateComposer();
    Z.transcribeBlob(blob, lang).then(function (res) {
      if (seq !== voice.seq) return;
      voice.transcribing = false;
      completeCoachDictation(base, String((res && res.text) || ''));
    }).catch(function () {
      if (seq !== voice.seq) return;
      voice.transcribing = false;
      completeCoachDictation(base, '', { error: 'Could not transcribe that recording.' });
    });
  }
  function completeCoachDictation(baseText, finalText, opts) {
    opts = opts || {};
    if (voice.noticeTimer) { clearTimeout(voice.noticeTimer); voice.noticeTimer = 0; }
    voice.live = null;
    voice.recorder = null;
    voice.recorderStopping = false;
    voice.busy = false;
    voice.transcribing = false;
    var shouldSend = voice.sendAfter;
    voice.sendAfter = false;
    setCoachMicUi('idle');
    setCoachMicStatus(false);
    var text = trimSpeech(finalText);
    var failure = opts.error || 'I did not catch that. Try again.';
    if (text) {
      applyCoachText(joinSpeechText(baseText, text), !shouldSend);
    } else {
      applyCoachText(baseText, false);
    }
    updateComposer();
    if (!text) coachVoiceNotice(failure);
    if (shouldSend) {
      if (els.input && trimText(els.input.value)) submitCoachInput();
      else if (text) coachVoiceNotice(failure);
    }
  }
  function startCoachRecording() {
    if (voice.busy || voice.live || voice.transcribing || voice.recorder) return;
    var md = navigator.mediaDevices;
    if (!md || typeof md.getUserMedia !== 'function') {
      coachVoiceNotice('Voice input is not available in this browser.');
      return;
    }
    var Z = window.ZivoTinyASR;
    var canLive = !!(Z && typeof Z.startLive === 'function');
    if (!canLive && typeof window.MediaRecorder !== 'function') {
      coachVoiceNotice('Voice input is not available in this browser.');
      return;
    }
    voice.seq += 1;
    var seq = voice.seq;
    voice.busy = true;
    voice.baseText = els.input ? els.input.value : '';
    var baseText = voice.baseText;
    var lang = voiceLang();
    var ac = canLive ? createVoiceAudioContext() : null;
    updateComposer();
    md.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }).then(function (stream) {
      if (seq !== voice.seq) {
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
        try { if (ac && ac.close) ac.close(); } catch (e) {}
        return;
      }
      voice.stream = stream;
      voice.busy = false;
      if (canLive) startCoachLiveRecording(stream, baseText, lang, ac);
      else startCoachBlobRecording(stream, baseText, lang);
      if (voice.sendAfter) {
        if (voice.live && !voice.live.stopped) stopCoachLiveRecording();
        else if (voice.recorder && !voice.recorderStopping) stopCoachBlobRecording();
      }
    }).catch(function (err) {
      if (seq !== voice.seq) return;
      voice.busy = false;
      voice.sendAfter = false;
      try { if (ac && ac.close) ac.close(); } catch (e) {}
      setCoachMicUi('idle');
      coachVoiceNotice('Microphone unavailable: ' + ((err && err.message) || 'permission needed'), 4200);
    });
  }
  function toggleCoachVoice() {
    if (state.pending || voice.transcribing) return;
    if (voice.live) {
      if (!voice.live.stopped) stopCoachLiveRecording();
      return;
    }
    if (voice.recorder) {
      if (!voice.recorderStopping) stopCoachBlobRecording();
      return;
    }
    if (voice.busy) return;
    startCoachRecording();
  }
  function finishCoachVoiceAndSend() {
    if (state.pending) return;
    if (!coachVoiceActive()) return;
    if (voice.sendAfter) return;
    voice.sendAfter = true;
    if (voice.live) {
      if (!voice.live.stopped) stopCoachLiveRecording();
      updateComposer();
      return;
    }
    if (voice.recorder) {
      if (!voice.recorderStopping) stopCoachBlobRecording();
      updateComposer();
      return;
    }
    // Permission is still opening or local transcription is finishing; the
    // completion paths read voice.sendAfter and send once the text is ready.
    updateComposer();
  }
  function cancelCoachVoice() {
    if (!coachVoiceActive()) return;
    voice.seq += 1;
    var live = voice.live;
    var wasLive = !!live;
    var baseText = live ? live.baseText : (voice.blobBaseText || voice.baseText || '');
    if (voice.noticeTimer) { clearTimeout(voice.noticeTimer); voice.noticeTimer = 0; }
    if (live) {
      if (live.timer) { clearInterval(live.timer); live.timer = 0; }
      try { if (live.session && !live.session.closed) live.session.cancel(); } catch (e) {}
      try {
        if (live.backupRec && live.backupRec.state !== 'inactive') {
          live.backupRec.ondataavailable = null;
          live.backupRec.onstop = null;
          live.backupRec.stop();
        }
      } catch (e) {}
      cleanupVoiceAudio(live);
      try { if (live.stream) live.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    }
    var rec = voice.recorder;
    if (rec) {
      try {
        rec.onstop = null;
        rec.ondataavailable = null;
        if (rec.state !== 'inactive') rec.stop();
      } catch (e) {}
    }
    stopCoachVoiceTracks();
    voice.live = null;
    voice.recorder = null;
    voice.recorderStopping = false;
    voice.chunks = [];
    voice.busy = false;
    voice.transcribing = false;
    voice.sendAfter = false;
    voice.blobBaseText = '';
    setCoachMicUi('idle');
    setCoachMicStatus(false);
    if (wasLive && els.input) applyCoachText(baseText, false);
    updateComposer();
  }

  // ── History + sending ──────────────────────────────────────────────────
  function buildHistory(messages) {
    var hist = [];
    messages.forEach(function (m) {
      if (!m || (m.role !== 'user' && m.role !== 'assistant')) return;
      if (m.pending || m.error || !trimText(m.content)) return;
      hist.push({ role: m.role, content: String(m.content).slice(0, 1800) });
    });
    return hist.slice(-MAX_HISTORY);
  }
  function contextPayload(c) {
    if (c && c.active && c.session_id) {
      return { session_id: c.session_id, ord: c.ord, item_id: c.item_id, label: c.label || '' };
    }
    return { label: (c && c.label) || 'Practice shelf' };
  }
  function clearRequestTimer() {
    if (state.timer) { clearTimeout(state.timer); state.timer = 0; }
  }
  function finishRequest() {
    clearRequestTimer();
    state.abortCtrl = null;
  }
  function setFinal(msg) {
    if (state.pendingMsg !== msg) return;
    finishRequest();
    var idx = state.messages.indexOf(msg);
    if (idx < 0) state.messages.push(msg);
    msg.pending = false;
    delete msg._row;
    delete msg._body;
    delete msg._raf;
    state.pending = false;
    state.pendingMsg = null;
    state.lastFailedText = '';
    saveStored();
    renderThread();
    updateComposer();
    scrollBottom(true);
  }
  function failPending(msg, message, opts) {
    if (state.pendingMsg !== msg) return;
    opts = opts || {};
    finishRequest();
    msg.pending = false;
    msg.error = message;
    msg.errorRetry = opts.retry !== false;
    msg.errorSignIn = !!opts.signIn;
    delete msg._row;
    delete msg._body;
    delete msg._raf;
    var idx = state.messages.indexOf(msg);
    if (idx < 0) state.messages.push(msg);
    state.pending = false;
    state.pendingMsg = null;
    saveStored();
    renderThread();
    updateComposer();
    scrollBottom(true);
  }
  function stopPending(msg) {
    if (state.pendingMsg !== msg) return;
    finishRequest();
    if (msg._raf) { try { cancelAnimationFrame(msg._raf); } catch (e) {} msg._raf = 0; }
    var partial = trimText(msg.content);
    state.pending = false;
    state.pendingMsg = null;
    if (partial) {
      msg.pending = false;
      msg.stopped = true;
      msg.fallback = false;
      delete msg._row; delete msg._body; delete msg._raf;
      if (state.messages.indexOf(msg) < 0) state.messages.push(msg);
      saveStored();
      renderThread();
      scrollBottom(true);
    } else {
      if (msg._row && msg._row.parentNode) msg._row.parentNode.removeChild(msg._row);
      renderStarterAreas();
    }
    updateComposer();
  }
  function stopActive() {
    var msg = state.pendingMsg;
    if (!state.pending) return;
    var ctrl = state.abortCtrl;
    finishRequest();
    if (ctrl) { try { ctrl.abort(); } catch (e) {} }
    if (msg) stopPending(msg);
  }
  function retryLast() {
    if (state.pending || !state.lastFailedText) return;
    var last = state.messages[state.messages.length - 1];
    if (last && last.role === 'assistant' && last.error) {
      state.messages.pop();
    }
    renderThread();
    sendMessage(state.lastFailedText, { noUser: true });
  }
  function sendMessage(rawText, opts) {
    opts = opts || {};
    if (state.pending) return;
    var text = trimText(rawText).slice(0, MAX_CHARS);
    if (!text) return;
    cancelCoachVoice();
    syncContext(true);
    var c = state.ctx || readContext();
    var histSource = state.messages;
    if (opts.noUser) {
      for (var hi = state.messages.length - 1; hi >= 0; hi--) {
        if (state.messages[hi] && state.messages[hi].role === 'user') {
          histSource = state.messages.slice(0, hi).concat(state.messages.slice(hi + 1));
          break;
        }
      }
    }
    var history = buildHistory(histSource);
    var payload = contextPayload(c);
    if (!opts.noUser) {
      state.messages.push({ role: 'user', content: text, ctx: c.active ? ('Q.' + (c.qno || pad2(Number(c.ord || 0) + 1)) + ' · ' + (c.topic || 'Practice')) : '' });
      if (state.messages.length > MAX_STORE) state.messages = state.messages.slice(-MAX_STORE);
    }
    state.lastFailedText = text;
    state.pending = true;
    if (els.input) { els.input.value = ''; autoGrow(); }
    renderThread();
    var pendingMsg = { role: 'assistant', content: '', pending: true, phase: 'Reading the question…', fallback: false };
    state.pendingMsg = pendingMsg;
    pendingMsg._row = createMessageEl(pendingMsg, state.messages.length);
    els.thread.appendChild(pendingMsg._row);
    if (els.suggest) els.suggest.hidden = true;
    updateComposer();
    scrollBottom(true);
    requestCoach(text, history, payload, pendingMsg, 0);
  }
  function retryWithContext(message, history, pendingMsg, attempt, c) {
    var fresh = c || readContext();
    syncContext(true);
    var payload = contextPayload(fresh);
    pendingMsg.content = '';
    pendingMsg.phase = 'Reading the question…';
    delete pendingMsg._body;
    if (pendingMsg._row && pendingMsg._row.parentNode) pendingMsg._row.parentNode.removeChild(pendingMsg._row);
    pendingMsg._row = createMessageEl(pendingMsg, state.messages.length);
    els.thread.appendChild(pendingMsg._row);
    scrollBottom(true);
    requestCoach(message, history, payload, pendingMsg, attempt + 1);
  }
  function requestCoach(message, history, payload, pendingMsg, attempt) {
    var ctrl = new AbortController();
    state.abortCtrl = ctrl;
    var timedOut = false;
    clearRequestTimer();
    state.timer = setTimeout(function () {
      timedOut = true;
      try { ctrl.abort(); } catch (e) {}
    }, 75000);
    fetch('/api/prep/coach', {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
      body: JSON.stringify({ message: message, history: history, context: payload, stream: true }),
      signal: ctrl.signal
    }).then(function (res) {
      if (state.pendingMsg !== pendingMsg) { return; }
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (data) {
          if (state.pendingMsg !== pendingMsg) return;
          handleHttpError(res.status, data || {}, message, history, pendingMsg, attempt, ctrl);
        });
      }
      var ctype = String(res.headers.get('content-type') || '');
      if (ctype.indexOf('text/event-stream') < 0 || !res.body || typeof res.body.getReader !== 'function') {
        return res.json().then(function (data) {
          if (state.pendingMsg !== pendingMsg) return;
          if (data && data.ok && trimText(data.reply)) {
            pendingMsg.content = String(data.reply);
            pendingMsg.fallback = !!data.fallback;
            setFinal(pendingMsg);
          } else {
            failPending(pendingMsg, (data && data.error) || 'The coach could not reply. Try again.', { retry: true });
          }
        }).catch(function () {
          if (state.pendingMsg === pendingMsg) failPending(pendingMsg, 'The coach sent an unreadable reply. Try again.', { retry: true });
        });
      }
      return consumeSSE(res.body, pendingMsg).then(function (out) {
        if (state.pendingMsg !== pendingMsg) return;
        if (out.error) {
          failPending(pendingMsg, out.error, { retry: true });
          return;
        }
        var final = out.final || {};
        var reply = trimText(final.reply) || trimText(pendingMsg.content);
        if (!reply) {
          failPending(pendingMsg, 'The coach returned an empty reply. Try again.', { retry: true });
          return;
        }
        pendingMsg.content = reply;
        pendingMsg.fallback = !!final.fallback;
        setFinal(pendingMsg);
      });
    }).catch(function (err) {
      if (state.pendingMsg !== pendingMsg) return;
      if (err && err.name === 'AbortError') {
        if (timedOut) failPending(pendingMsg, 'The coach took too long to reply. Try again.', { retry: true });
        else stopPending(pendingMsg);
        return;
      }
      failPending(pendingMsg, 'Could not reach the coach. Check your connection and try again.', { retry: true });
    });
  }
  function handleHttpError(status, data, message, history, pendingMsg, attempt, ctrl) {
    clearRequestTimer();
    if (state.pendingMsg !== pendingMsg) return;
    if (ctrl && state.abortCtrl === ctrl) state.abortCtrl = null;
    if (status === 409 && (data.error_code === 'context_changed') && attempt < 1) {
      retryWithContext(message, history, pendingMsg, attempt, null);
      return;
    }
    var code = String(data.error_code || '');
    var guestLimit = !!(data.guest_limit || data.auth_required || code === 'guest_limit');
    var err = trimText(data.error);
    if (guestLimit) {
      failPending(pendingMsg, err || 'Your guest preview has ended. Sign in with Google to keep asking Zivo.', { retry: false, signIn: true });
      return;
    }
    if (status === 429) {
      failPending(pendingMsg, err || 'You have reached the chat limit for now. Try again in a little while.', { retry: false, signIn: false });
      return;
    }
    failPending(pendingMsg, err || 'The coach could not reply right now. Try again.', { retry: true });
  }
  function consumeSSE(body, pendingMsg) {
    return new Promise(function (resolve) {
      var reader = body.getReader();
      var decoder = new TextDecoder('utf-8');
      var buffer = '', eventName = '', dataLines = [], finalPayload = null, errorText = '', closed = false;
      function dispatch() {
        if (!dataLines.length && !eventName) return;
        var payload = {};
        if (dataLines.length) {
          try { payload = JSON.parse(dataLines.join('\n')); } catch (e) { payload = {}; }
        }
        if (eventName === 'answer') {
          if (state.pendingMsg === pendingMsg) {
            if (payload.reset) { pendingMsg.content = ''; }
            else if (typeof payload.text === 'string') { pendingMsg.content = payload.text; }
            updateStreamRow(pendingMsg);
          }
        } else if (eventName === 'phase') {
          if (state.pendingMsg === pendingMsg && payload.phase) {
            pendingMsg.phase = PHASES[payload.phase] || 'Thinking it through…';
            updatePhase(pendingMsg);
          }
        } else if (eventName === 'done') {
          finalPayload = payload || {};
        } else if (eventName === 'error') {
          var inner = payload && payload.payload;
          errorText = (inner && inner.error) || payload.error || 'The coach could not reply. Try again.';
        }
        eventName = ''; dataLines = [];
      }
      function consumeLine(line) {
        if (line.slice(-1) === '\r') line = line.slice(0, -1);
        if (!line) { dispatch(); return; }
        if (line.charAt(0) === ':') return;
        if (line.indexOf('event:') === 0) eventName = line.slice(6).trim();
        else if (line.indexOf('data:') === 0) dataLines.push(line.slice(5).replace(/^ /, ''));
      }
      function finish() {
        if (closed) return;
        closed = true;
        try { reader.releaseLock(); } catch (e) {}
        resolve({ final: finalPayload, error: errorText });
      }
      function pump() {
        return reader.read().then(function (part) {
          if (closed) return;
          if (part.done) {
            buffer += decoder.decode();
            if (buffer) { consumeLine(buffer); buffer = ''; }
            dispatch();
            finish();
            return;
          }
          buffer += decoder.decode(part.value, { stream: true });
          var idx;
          while ((idx = buffer.indexOf('\n')) !== -1) {
            consumeLine(buffer.slice(0, idx));
            buffer = buffer.slice(idx + 1);
          }
          if (finalPayload || errorText) {
            try { reader.cancel(); } catch (e) {}
            finish();
            return;
          }
          return pump();
        }).catch(function () { finish(); });
      }
      pump();
    });
  }
  function updatePhase(msg) {
    if (state.pendingMsg !== msg || !msg._row) return;
    var typing = msg._row.querySelector('.coach-typing');
    if (typing) {
      var spans = typing.querySelectorAll('span');
      if (spans.length > 1) spans[spans.length - 1].textContent = msg.phase || 'Thinking it through…';
      return;
    }
    if (!msg.content) {
      var old = msg._row.querySelector('.coach-bot-body');
      if (!old) msg._row.appendChild(phaseTyping(msg));
    }
  }
  function updateStreamRow(msg) {
    if (state.pendingMsg !== msg || !msg._row) return;
    if (!trimText(msg.content)) return;
    var row = msg._row;
    var body = row.querySelector('.coach-bot-body');
    if (!body) {
      var typing = row.querySelector('.coach-typing');
      if (typing) typing.remove();
      body = mk('div', 'coach-bot-body');
      row.appendChild(body);
    }
    if (msg._raf) return;
    msg._raf = requestAnimationFrame(function () {
      msg._raf = 0;
      if (state.pendingMsg !== msg) return;
      var current = msg._row && msg._row.querySelector('.coach-bot-body');
      if (current) renderMarkdown(msg.content, current);
      scrollBottom(false);
    });
  }

  // ── Open / hide / mobile popup sheet ───────────────────────────────────
  function isCompact() { return window.innerWidth < 1100; }
  function isSideSheet() {
    return isCompact() && !!(window.matchMedia && window.matchMedia('(max-height: 540px) and (orientation: landscape)').matches);
  }
  function isChatOpen() { return document.body.classList.contains('mcq-chat-open'); }

  function updateSizeControls() {
    var tall = document.body.classList.contains('mcq-chat-tall');
    if (els.sizeBtn) {
      els.sizeBtn.setAttribute('aria-expanded', tall ? 'true' : 'false');
      els.sizeBtn.setAttribute('aria-label', tall ? 'Collapse chat' : 'Expand chat');
      els.sizeBtn.title = tall ? 'Collapse chat' : 'Expand chat';
    }
  }
  function setTall(tall) {
    var on = !!tall && isCompact() && !isSideSheet();
    document.body.classList.toggle('mcq-chat-tall', on);
    updateSizeControls();
    if (on && els.thread) {
      setTimeout(function () { scrollBottom(true); }, 310);
    }
  }
  function syncBackgroundInert(on) {
    var targets = [
      document.getElementById('mcqMain'),
      document.getElementById('prepRoom'),
      document.querySelector('.mcq-top'),
      document.querySelector('.mcq-foot'),
      document.querySelector('.mcq-skip')
    ];
    targets.forEach(function (el) {
      if (!el) return;
      if (on) {
        if (!el.hasAttribute('data-coach-inert')) {
          el.setAttribute('data-coach-inert', '1');
          el.setAttribute('inert', '');
          el.inert = true;
        }
      } else if (el.hasAttribute('data-coach-inert')) {
        el.removeAttribute('data-coach-inert');
        el.removeAttribute('inert');
        el.inert = false;
      }
    });
  }
  function syncCoachMode() {
    if (!els.coach) return;
    var compact = isCompact();
    if (compact) {
      els.coach.setAttribute('role', 'dialog');
      if (isChatOpen()) els.coach.setAttribute('aria-modal', 'true');
      else els.coach.removeAttribute('aria-modal');
      if (isSideSheet()) {
        document.body.classList.remove('mcq-chat-tall');
        updateSizeControls();
      }
    } else {
      els.coach.removeAttribute('role');
      els.coach.removeAttribute('aria-modal');
      document.body.classList.remove('mcq-chat-tall');
      els.coach.style.transform = '';
      if (els.scrim) els.scrim.style.opacity = '';
      updateSizeControls();
    }
    syncBackgroundInert(compact && isChatOpen());
  }

  function setChatOpen(open, persist, opts) {
    opts = opts || {};
    var body = document.body;
    var wasOpen = body.classList.contains('mcq-chat-open');
    if (!!open === wasOpen) {
      if (els.launcher) els.launcher.setAttribute('aria-expanded', open ? 'true' : 'false');
      syncCoachMode();
      return;
    }
    body.classList.toggle('mcq-chat-open', !!open);
    body.classList.toggle('mcq-chat-closed', !open);
    document.documentElement.classList.toggle('mcq-chat-lock', !!open);
    if (!open) {
      cancelCoachVoice();
      body.classList.remove('mcq-chat-tall');
      body.classList.remove('mcq-coach-dragging');
      if (els.coach) {
        els.coach.style.transform = '';
        els.coach.style.opacity = '';
      }
      if (els.scrim) els.scrim.style.opacity = '';
    }
    if (els.launcher) els.launcher.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (persist) { try { localStorage.setItem(OPEN_KEY, open ? 'open' : 'closed'); } catch (e) {} }
    var compact = isCompact();
    syncCoachMode();
    updateSizeControls();
    var interactive = opts.focus !== false;
    if (open) {
      syncContext(true);
      scrollBottom(true);
      autoGrow();
      if (compact) {
        requestAnimationFrame(function () { scrollBottom(true); });
      }
      if (interactive && !wasOpen) {
        if (!compact && els.input) {
          try { els.input.focus({ preventScroll: true }); } catch (e) {}
        } else if (compact && els.coach) {
          try { els.coach.focus({ preventScroll: true }); } catch (e) {}
        }
      }
    } else if (interactive && wasOpen) {
      var focusTarget = document.body.classList.contains('prep-immersive') ? $('prepAskBtn') : els.launcher;
      if (focusTarget && typeof focusTarget.focus === 'function') {
        try { focusTarget.focus({ preventScroll: true }); } catch (e) {}
      }
    }
  }
  function onBreakpointChange(e) {
    syncCoachMode();
    var saved = '';
    try { saved = localStorage.getItem(OPEN_KEY) || ''; } catch (err) {}
    if (saved === 'open' || saved === 'closed') return;
    setChatOpen(!!(e && e.matches), false, { focus: false });
  }

  // Drag the mobile popup sheet down to dismiss, or flick it up to expand.
  function bindSheetDrag() {
    var grab = els.grab;
    if (!grab || !els.coach) return;
    var drag = { active: false, id: null, startY: 0, startX: 0, dy: 0, t0: 0, moved: false, suppressClick: false };
    grab.addEventListener('pointerdown', function (e) {
      if (!isCompact() || isSideSheet() || !isChatOpen()) return;
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      drag.active = true; drag.id = e.pointerId;
      drag.startY = e.clientY; drag.startX = e.clientX;
      drag.dy = 0; drag.t0 = Date.now(); drag.moved = false;
      grab.classList.add('is-dragging');
      document.body.classList.add('mcq-coach-dragging');
      try { grab.setPointerCapture(e.pointerId); } catch (err) {}
      e.preventDefault();
    });
    grab.addEventListener('pointermove', function (e) {
      if (!drag.active || e.pointerId !== drag.id) return;
      var dy = e.clientY - drag.startY;
      var dx = e.clientX - drag.startX;
      if (!drag.moved && (Math.abs(dy) > 6 || Math.abs(dx) > 6)) drag.moved = true;
      drag.dy = dy;
      var ty = dy < 0 ? dy * 0.35 : dy;
      els.coach.style.transform = 'translate3d(0,' + ty.toFixed(1) + 'px,0)';
      if (els.scrim) els.scrim.style.opacity = String(Math.max(0.18, 1 - Math.max(0, dy) / 360));
      if (e.cancelable) e.preventDefault();
    });
    function endDrag(e) {
      if (!drag.active || (e && e.pointerId !== undefined && e.pointerId !== drag.id)) return;
      drag.active = false;
      grab.classList.remove('is-dragging');
      document.body.classList.remove('mcq-coach-dragging');
      els.coach.style.transform = '';
      if (els.scrim) els.scrim.style.opacity = '';
      var dy = drag.dy;
      var dt = Math.max(1, Date.now() - drag.t0);
      var fast = Math.abs(dy) / dt > 0.55;
      var tall = document.body.classList.contains('mcq-chat-tall');
      if (drag.moved) {
        drag.suppressClick = true;
        setTimeout(function () { drag.suppressClick = false; }, 80);
        if (dy > 88 || (fast && dy > 32)) {
          setChatOpen(false, true);
        } else if (dy < -34 && !tall) {
          setTall(true);
        } else if (tall && dy > 46) {
          setTall(false);
        }
      } else if (dt < 550) {
        drag.suppressClick = true;
        setTimeout(function () { drag.suppressClick = false; }, 80);
        setTall(!tall);
      }
      drag.dy = 0;
      drag.moved = false;
    }
    grab.addEventListener('pointerup', endDrag);
    grab.addEventListener('pointercancel', endDrag);
    grab.addEventListener('lostpointercapture', function () { if (drag.active) endDrag(); });
    grab.addEventListener('click', function () {
      if (drag.suppressClick) { drag.suppressClick = false; return; }
      if (!isCompact() || isSideSheet()) return;
      setTall(!document.body.classList.contains('mcq-chat-tall'));
    });
  }

  function onCoachKeydown(e) {
    if (e.key === 'Escape' && coachVoiceActive() && !state.pending) {
      e.preventDefault();
      e.stopPropagation();
      cancelCoachVoice();
      return;
    }
    if (!isChatOpen() || !isCompact()) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      setChatOpen(false, true);
      return;
    }
    if (e.key !== 'Tab' || !els.coach) return;
    var items = Array.prototype.filter.call(
      els.coach.querySelectorAll('button:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'),
      function (el) { return el.offsetParent !== null && getComputedStyle(el).visibility !== 'hidden'; }
    );
    if (!items.length) return;
    var first = items[0];
    var last = items[items.length - 1];
    var active = document.activeElement;
    if (e.shiftKey) {
      if (active === first || active === els.coach || !els.coach.contains(active)) {
        e.preventDefault();
        last.focus();
      }
    } else if (active === last || !els.coach.contains(active)) {
      e.preventDefault();
      first.focus();
    }
  }
  function newChat() {
    cancelCoachVoice();
    if (state.pending) stopActive();
    state.messages = [];
    state.lastFailedText = '';
    state.pendingMsg = null;
    state.pending = false;
    renderThread();
    if (els.thread) els.thread.scrollTop = 0;
    saveStored();
    updateComposer();
    if (els.input) { els.input.value = ''; autoGrow(); }
    syncContext(true);
    if (els.input && window.innerWidth >= 1100) { try { els.input.focus({ preventScroll: true }); } catch (e) {} }
  }

  function init() {
    if (state.started) return;
    state.started = true;
    els.coach = $('mcqCoach');
    els.thread = $('coachThread');
    els.suggest = $('coachSuggest');
    els.input = $('coachInput');
    els.form = $('coachForm');
    els.send = $('coachSendBtn');
    els.hide = $('coachHideBtn');
    els.sizeBtn = $('coachSizeBtn');
    els.grab = $('coachGrab');
    els.newBtn = $('coachNewBtn');
    els.launcher = $('coachLauncher');
    els.scrim = $('coachScrim');
    els.ctx = $('coachContext');
    els.ctxText = $('coachContextText');
    els.ctxTag = $('coachContextTag');
    els.mic = $('coachMicBtn');
    els.micStatus = $('coachMicLive');
    els.micLabel = els.micStatus ? els.micStatus.querySelector('.coach-mic-live-label') : null;
    els.micTime = els.micStatus ? els.micStatus.querySelector('.coach-mic-live-time') : null;
    els.keyhint = els.form ? els.form.querySelector('.coach-keyhint') : null;
    if (!els.coach || !els.thread || !els.input || !els.form) return;

    var initialCtx = readContext();
    state.ctx = initialCtx;
    state.ctxSig = ctxSignature(initialCtx);
    state.threadKey = threadKeyFor(initialCtx);
    state.messages = loadThread(state.threadKey);
    // Normalize the initial open/closed classes (inline body script usually set them).
    if (!document.body.classList.contains('mcq-chat-open') && !document.body.classList.contains('mcq-chat-closed')) {
      var savedOpen = 'open';
      try { savedOpen = localStorage.getItem(OPEN_KEY) || ''; } catch (e) {}
      var shouldOpen = savedOpen === 'open' || (savedOpen !== 'closed' && window.innerWidth >= 1100);
      document.body.classList.toggle('mcq-chat-open', shouldOpen);
      document.body.classList.toggle('mcq-chat-closed', !shouldOpen);
    }
    document.documentElement.classList.toggle('mcq-chat-lock', document.body.classList.contains('mcq-chat-open'));
    if (els.launcher) els.launcher.setAttribute('aria-expanded', document.body.classList.contains('mcq-chat-open') ? 'true' : 'false');

    applyContextUi(initialCtx);
    renderThread();
    updateComposer();
    autoGrow();
    scrollBottom(true);

    if (els.hide) els.hide.addEventListener('click', function () { setChatOpen(false, true); });
    if (els.launcher) els.launcher.addEventListener('click', function () { setChatOpen(true, true); });
    if (els.scrim) els.scrim.addEventListener('click', function () { setChatOpen(false, true); });
    if (els.newBtn) els.newBtn.addEventListener('click', newChat);
    if (els.sizeBtn) els.sizeBtn.addEventListener('click', function () {
      if (!isCompact() || isSideSheet()) return;
      setTall(!document.body.classList.contains('mcq-chat-tall'));
    });
    bindSheetDrag();
    document.addEventListener('keydown', onCoachKeydown);
    syncCoachMode();
    updateSizeControls();

    // Give the rail or the popup sheet the right mode on rotation and resize,
    // unless the learner has already chosen open or closed for themselves.
    if (window.matchMedia) {
      var mq = window.matchMedia('(min-width: 1100px)');
      if (mq.addEventListener) mq.addEventListener('change', onBreakpointChange);
      else if (mq.addListener) mq.addListener(onBreakpointChange);
      window.addEventListener('orientationchange', function () {
        setTimeout(function () { onBreakpointChange({ matches: window.innerWidth >= 1100 }); }, 80);
      });
      window.addEventListener('resize', function () {
        syncCoachMode();
      });
    }

    els.input.addEventListener('input', function () { autoGrow(); updateComposer(); });
    els.input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (state.pending) return;
        if (coachVoiceActive() || trimText(els.input.value)) {
          els.form.requestSubmit ? els.form.requestSubmit() : els.form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
        }
      }
    });
    if (els.mic) els.mic.addEventListener('click', function (e) {
      e.preventDefault();
      toggleCoachVoice();
    });
    els.form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (state.pending) { stopActive(); return; }
      if (coachVoiceActive()) { finishCoachVoiceAndSend(); return; }
      var text = trimText(els.input.value);
      if (text) sendMessage(text);
    });
    els.thread.addEventListener('scroll', function () {
      state.stick = (els.thread.scrollHeight - els.thread.scrollTop - els.thread.clientHeight) < 130;
    }, { passive: true });
    window.addEventListener('zivo:coach-context', function () { syncContext(false); });

    setInterval(function () { syncContext(false); }, 280);
  }

  window.ZivoMcqCoach = {
    __installed: true,
    state: function () {
      return {
        pending: !!state.pending,
        open: document.body.classList.contains('mcq-chat-open'),
        expanded: document.body.classList.contains('mcq-chat-tall'),
        threadKey: state.threadKey || '',
        context: state.ctx ? {
          active: !!state.ctx.active, qno: state.ctx.qno || '', topic: state.ctx.topic || '',
          label: state.ctx.label || '', solved: !!state.ctx.solved, correct: state.ctx.correct
        } : null,
        messages: state.messages.map(function (m) {
          return { role: m.role, content: String(m.content || ''), pending: !!m.pending, error: m.error || '',
            fallback: !!m.fallback, stopped: !!m.stopped, ctx: m.ctx || '' };
        }),
        voice: {
          available: !!(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === 'function' &&
            ((window.ZivoTinyASR && typeof ZivoTinyASR.startLive === 'function') || typeof window.MediaRecorder === 'function')),
          active: coachVoiceActive(),
          listening: !!((voice.live && !voice.live.stopped) || (voice.recorder && !voice.recorderStopping)),
          transcribing: !!voice.transcribing || !!(voice.live && voice.live.stopped) || !!voice.recorderStopping
        }
      };
    },
    open: function () { setChatOpen(true, true); },
    hide: function () { setChatOpen(false, true); },
    newChat: newChat
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
