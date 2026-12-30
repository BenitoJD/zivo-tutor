/* Ask Zivo - the always-on MCQ coach chat rail for the standalone /mcq/ product.
   Reads the live open-question context from ZivoPrep.coachContext(), streams
   grounded replies from POST /api/prep/coach, and persists the thread locally. */
(function () {
  'use strict';
  if (window.ZivoMcqCoach && window.ZivoMcqCoach.__installed) return;

  var OPEN_KEY = 'zivo-mcq-coach';
  var STORE_KEY = 'zivo-mcq-coach-v1';
  var MAX_STORE = 40;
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
    started: false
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
  function loadStored() {
    try {
      var raw = JSON.parse(localStorage.getItem(STORE_KEY) || 'null');
      var list = raw && Array.isArray(raw.messages) ? raw.messages : [];
      var out = [];
      list.forEach(function (m) {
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
    } catch (e) { return []; }
  }
  function saveStored() {
    try {
      var list = [];
      state.messages.forEach(function (m) {
        if (!m || (m.role !== 'user' && m.role !== 'assistant')) return;
        if (m.pending || m.error || !trimText(m.content)) return;
        var row = { role: m.role, content: String(m.content).slice(0, 6000) };
        if (m.role === 'user' && m.ctx) row.ctx = m.ctx;
        if (m.role === 'assistant') { row.fallback = !!m.fallback; row.stopped = !!m.stopped; }
        list.push(row);
      });
      localStorage.setItem(STORE_KEY, JSON.stringify({ v: 1, messages: list.slice(-MAX_STORE) }));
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
  function syncContext(force) {
    var c = readContext();
    var sig = ctxSignature(c);
    if (!force && sig === state.ctxSig) return;
    state.ctx = c;
    state.ctxSig = sig;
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
    if (els.input) els.input.placeholder = ui.placeholder;
    applyWelcomeCopy(c);
    renderStarterAreas();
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
    if (state.pending) {
      els.send.disabled = false;
      els.send.classList.add('is-stop');
      els.send.innerHTML = STOP_SVG;
      els.send.setAttribute('aria-label', 'Stop reply');
      els.send.title = 'Stop reply';
    } else {
      els.send.classList.remove('is-stop');
      els.send.innerHTML = SEND_SVG;
      var empty = !trimText(els.input.value);
      els.send.disabled = empty;
      els.send.setAttribute('aria-label', 'Send message');
      els.send.title = 'Send message';
    }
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

  // ── Open / hide ────────────────────────────────────────────────────────
  function setChatOpen(open, persist, opts) {
    opts = opts || {};
    var body = document.body;
    var wasOpen = body.classList.contains('mcq-chat-open');
    if (!!open === wasOpen) {
      if (els.launcher) els.launcher.setAttribute('aria-expanded', open ? 'true' : 'false');
      return;
    }
    body.classList.toggle('mcq-chat-open', !!open);
    body.classList.toggle('mcq-chat-closed', !open);
    document.documentElement.classList.toggle('mcq-chat-lock', !!open);
    if (els.launcher) els.launcher.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (persist) { try { localStorage.setItem(OPEN_KEY, open ? 'open' : 'closed'); } catch (e) {} }
    var interactive = opts.focus !== false;
    if (open) {
      syncContext(true);
      scrollBottom(true);
      autoGrow();
      if (interactive && !wasOpen && els.input && window.innerWidth >= 1100) {
        try { els.input.focus({ preventScroll: true }); } catch (e) {}
      }
    } else if (interactive && wasOpen) {
      var focusTarget = document.body.classList.contains('prep-immersive') ? $('prepAskBtn') : els.launcher;
      if (focusTarget && typeof focusTarget.focus === 'function') {
        try { focusTarget.focus({ preventScroll: true }); } catch (e) {}
      }
    }
  }
  function onBreakpointChange(e) {
    var saved = '';
    try { saved = localStorage.getItem(OPEN_KEY) || ''; } catch (err) {}
    if (saved === 'open' || saved === 'closed') return;
    setChatOpen(!!(e && e.matches), false, { focus: false });
  }
  function newChat() {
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
    els.newBtn = $('coachNewBtn');
    els.launcher = $('coachLauncher');
    els.scrim = $('coachScrim');
    els.ctx = $('coachContext');
    els.ctxText = $('coachContextText');
    els.ctxTag = $('coachContextTag');
    if (!els.coach || !els.thread || !els.input || !els.form) return;

    state.messages = loadStored();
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

    syncContext(true);
    renderThread();
    updateComposer();
    autoGrow();
    scrollBottom(true);

    if (els.hide) els.hide.addEventListener('click', function () { setChatOpen(false, true); });
    if (els.launcher) els.launcher.addEventListener('click', function () { setChatOpen(true, true); });
    if (els.scrim) els.scrim.addEventListener('click', function () { setChatOpen(false, true); });
    if (els.newBtn) els.newBtn.addEventListener('click', newChat);

    // Give the rail or the overlay to match the width on rotation and resize,
    // unless the learner has already chosen open or closed for themselves.
    if (window.matchMedia) {
      var mq = window.matchMedia('(min-width: 1100px)');
      if (mq.addEventListener) mq.addEventListener('change', onBreakpointChange);
      else if (mq.addListener) mq.addListener(onBreakpointChange);
      window.addEventListener('orientationchange', function () {
        setTimeout(function () { onBreakpointChange({ matches: window.innerWidth >= 1100 }); }, 80);
      });
    }

    els.input.addEventListener('input', function () { autoGrow(); updateComposer(); });
    els.input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (state.pending) return;
        if (trimText(els.input.value)) els.form.requestSubmit ? els.form.requestSubmit() : els.form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      }
    });
    els.form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (state.pending) { stopActive(); return; }
      var text = trimText(els.input.value);
      if (text) sendMessage(text);
    });
    els.thread.addEventListener('scroll', function () {
      state.stick = (els.thread.scrollHeight - els.thread.scrollTop - els.thread.clientHeight) < 130;
    }, { passive: true });

    setInterval(function () { syncContext(false); }, 280);
  }

  window.ZivoMcqCoach = {
    __installed: true,
    state: function () {
      return {
        pending: !!state.pending,
        open: document.body.classList.contains('mcq-chat-open'),
        context: state.ctx ? {
          active: !!state.ctx.active, qno: state.ctx.qno || '', topic: state.ctx.topic || '',
          label: state.ctx.label || '', solved: !!state.ctx.solved, correct: state.ctx.correct
        } : null,
        messages: state.messages.map(function (m) {
          return { role: m.role, content: String(m.content || ''), pending: !!m.pending, error: m.error || '',
            fallback: !!m.fallback, stopped: !!m.stopped, ctx: m.ctx || '' };
        })
      };
    },
    open: function () { setChatOpen(true, true); },
    hide: function () { setChatOpen(false, true); },
    newChat: newChat
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
