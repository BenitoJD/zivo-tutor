/* Zivo visual learning interactions (learning chat v2, section D).
   Owns the interactive layer on top of diagrams and lessons:
   Tap-a-Part hotspots, hide-label self test, voice-synced narration (wraps playAnswer),
   Walk me through it, Scrub-the-mechanism, What-If sliders, Mnemonic scenes,
   Field-guide plates, Explain This Figure layers, Dial-a-Diagram chips, Figure lens,
   Build-to-Learn mini labs, Whiteboard co-solve, Snap and Mark, and Label-the-Diagram quiz.
   All state flows through window.ZivoLearning when present; every hook degrades silently. */
(function () {
  'use strict';
  if (window.__zivoLearningVisualsInstalled) return;
  window.__zivoLearningVisualsInstalled = true;

  var VERSION = '1.0.0';
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var WHITEBOARD_PROMPT = 'Zivo, this is my whiteboard working. Read it, circle the exact step where my reasoning breaks, and ask me one next-step question.';
  var FIGURE_LENS_PROMPT = 'Figure lens: look closely at this image. Break it into four parts: what I am seeing, how to read it (axes, units, legend, scale), what it means, and the trap to watch for. Then let me tap a region to ask about it.';
  var WAYS = ['Graph', 'Storyboard', 'Table', 'Flowchart', 'Cartoon'];

  var rowStates = new WeakMap();
  var cardStates = new WeakMap();

  /* ------------------------------------------------------------------ *
   *  Shared helpers
   * ------------------------------------------------------------------ */

  function injectCss() {
    try {
      var links = document.querySelectorAll('link[rel="stylesheet"]');
      for (var i = 0; i < links.length; i++) {
        var href = links[i].getAttribute('href') || '';
        if (href.indexOf('learning_visuals.css') >= 0) return;
      }
      var l = document.createElement('link');
      l.rel = 'stylesheet';
      l.href = '/features/learning_visuals.css';
      (document.head || document.documentElement).appendChild(l);
    } catch (e) {}
  }

  function ZL() {
    try { return window.ZivoLearning || null; } catch (e) { return null; }
  }

  function qs(sel, root) {
    try { return (root || document).querySelector(sel); } catch (e) { return null; }
  }
  function qsa(sel, root) {
    try { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); } catch (e) { return []; }
  }
  function isEl(n) { return !!(n && n.nodeType === 1); }
  function isObj(v) { return !!(v && typeof v === 'object'); }
  function normSpace(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }
  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
  function unique(arr) {
    var out = [];
    arr.forEach(function (x) { if (x != null && out.indexOf(x) < 0) out.push(x); });
    return out;
  }
  function shuffle(arr) {
    var a = arr.slice();
    for (var i = a.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var t = a[i]; a[i] = a[j]; a[j] = t;
    }
    return a;
  }
  function truncate(s, n) {
    s = normSpace(s);
    if (s.length <= n) return s;
    return s.slice(0, Math.max(0, n - 3)).replace(/\s+$/, '') + '...';
  }
  function labelKey(s) {
    var raw = normSpace(s).toLowerCase();
    var k = raw.replace(/[^a-z0-9]+/g, ' ').trim();
    return k || raw;
  }
  function tokensOf(s) { return labelKey(s).split(' ').filter(Boolean); }
  function textTokens(s) {
    return String(s == null ? '' : s).toLowerCase().replace(/[^a-z0-9\u00c0-\u024f]+/g, ' ').trim().split(/\s+/).filter(Boolean);
  }
  function fmtNum(v) {
    var n = Number(v);
    if (!isFinite(n)) return '';
    if (Math.abs(n - Math.round(n)) < 0.0001) return String(Math.round(n));
    return String(Math.round(n * 100) / 100);
  }
  function uid(prefix) {
    var Z = ZL();
    if (Z && typeof Z.uid === 'function') { try { var u = Z.uid(prefix || 'zl'); if (u) return String(u); } catch (e) {} }
    return (prefix || 'zl') + '-' + Math.random().toString(36).slice(2, 9);
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = String(text);
    return n;
  }
  function mkBtn(label, cls, onClick, attrs) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = cls || 'zlv-btn';
    if (label != null) b.textContent = String(label);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k) && attrs[k] != null) b.setAttribute(k, String(attrs[k]));
      }
    }
    if (typeof onClick === 'function') b.addEventListener('click', onClick);
    return b;
  }
  function mkSvg(tag, attrs, text) {
    var n = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k) && attrs[k] != null) n.setAttribute(k, String(attrs[k]));
      }
    }
    if (text != null) n.textContent = String(text);
    return n;
  }

  function plain(s) {
    var Z = ZL();
    if (Z && typeof Z.plain === 'function') {
      try { var p = Z.plain(s); if (p != null) return normSpace(p); } catch (e) {}
    }
    return normSpace(String(s == null ? '' : s).replace(/[*`_#]+/g, ''));
  }

  function zapi(action, payload) {
    var Z = ZL();
    if (!Z || typeof Z.api !== 'function') return Promise.resolve({});
    try {
      var p = Z.api(action, payload || {});
      if (p && typeof p.then === 'function') {
        return p.then(function (r) { return isObj(r) ? r : {}; }, function () { return {}; });
      }
      return Promise.resolve(isObj(p) ? p : {});
    } catch (e) { return Promise.resolve({}); }
  }

  function zask(text) {
    var Z = ZL();
    try { if (Z && typeof Z.ask === 'function') return Z.ask(text); } catch (e) {}
    try { if (typeof window.askFollowUp === 'function') return window.askFollowUp(text); } catch (e) {}
    try {
      var inp = document.getElementById('input');
      if (inp) {
        inp.value = text;
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        inp.focus();
      }
    } catch (e) {}
    return undefined;
  }

  function ztoast(msg) {
    var Z = ZL();
    if (Z && typeof Z.toast === 'function') { try { Z.toast(msg); return; } catch (e) {} }
    if (typeof window.toast === 'function') { try { window.toast(msg); return; } catch (e) {} }
    try {
      var t = document.querySelector('.zl-toast');
      if (!t) { t = el('div', 'zl-toast'); t.setAttribute('role', 'status'); document.body.appendChild(t); }
      t.textContent = String(msg || '');
      t.classList.add('is-on');
      clearTimeout(t.__zlTimer);
      t.__zlTimer = setTimeout(function () { t.classList.remove('is-on'); }, 2600);
    } catch (e) {}
  }

  function stopSpeech() {
    var Z = ZL();
    if (Z && typeof Z.stopSpeak === 'function') { try { Z.stopSpeak(); } catch (e) {} }
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
  }

  function getAudioEl() {
    try { if (typeof audioEl !== 'undefined' && audioEl) return audioEl; } catch (e) {}
    try { if (window.audioEl) return window.audioEl; } catch (e) {}
    return null;
  }

  function rowStateOf(row) {
    var st = rowStates.get(row);
    if (!st) { st = { panels: {}, container: null, activeCard: null, cardSt: null, opts: null }; rowStates.set(row, st); }
    return st;
  }

  function slideText(node) {
    var s = '';
    try { s = String(node == null ? '' : node).replace(/\s+/g, ' '); } catch (e) { s = ''; }
    return s.trim();
  }

  /* ------------------------------------------------------------------ *
   *  Lesson lookup + visual data helpers
   * ------------------------------------------------------------------ */

  function lessonFor(row, opts) {
    opts = opts || (row && row.__zlOpts) || {};
    try { if (isObj(opts.lesson)) return opts.lesson; } catch (e) {}
    var Z = ZL();
    if (Z) {
      try {
        if (typeof Z.lessonFor === 'function') {
          var a = Z.lessonFor(opts);
          if (isObj(a)) return a;
        }
      } catch (e) {}
      try {
        if (Z.state && isObj(Z.state.lessons) && row && row.dataset && row.dataset.messageId != null) {
          var b = Z.state.lessons[String(row.dataset.messageId)];
          if (isObj(b)) return b;
        }
      } catch (e) {}
      try {
        if (typeof Z.lessonForRow === 'function' && row) {
          var c = Z.lessonForRow(row);
          if (isObj(c)) return c;
        }
      } catch (e) {}
    }
    return null;
  }

  function visualFor(lesson) {
    return (lesson && isObj(lesson.visual)) ? lesson.visual : null;
  }

  function figureFor(lesson) {
    var v = visualFor(lesson);
    if (!v) return null;
    if (isObj(v.figure)) return v.figure;
    if (lesson && isObj(lesson.figure)) return lesson.figure;
    if (String(v.kind || '').toLowerCase() === 'figure' && (v.see || v.read || v.means || v.trap || Array.isArray(v.regions))) return v;
    return null;
  }

  function searchStoryList(list, key) {
    if (!Array.isArray(list)) return '';
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      if (!it) continue;
      var lab = typeof it === 'string' ? it : (it.label || it.name || it.title || '');
      if (labelKey(lab) === key) {
        if (typeof it === 'string') return '';
        return plain(it.detail || it.note || it.text || '');
      }
    }
    return '';
  }

  function hotspotDesc(lesson, label) {
    var key = labelKey(label);
    if (!key || !lesson) return '';
    var h = lesson.hotspots;
    if (h && typeof h === 'object') {
      for (var k in h) {
        if (Object.prototype.hasOwnProperty.call(h, k) && labelKey(k) === key) return plain(h[k]);
      }
    }
    var v = visualFor(lesson);
    if (v) {
      var d = '';
      if (v.plate) d = searchStoryList(v.plate.pins, key);
      if (!d && v.mnemonic) d = searchStoryList(v.mnemonic.items, key);
      var fig = figureFor(lesson);
      if (!d && fig) d = searchStoryList(fig.regions, key);
      if (!d && Array.isArray(v.steps)) d = searchStoryList(v.steps, key);
      if (d) return d;
    }
    return '';
  }

  function normalizePredict(raw) {
    if (!isObj(raw)) return null;
    var options = [];
    if (Array.isArray(raw.options)) raw.options.forEach(function (o) { var t = normSpace(o); if (t) options.push(t); });
    if (options.length < 2) return null;
    options = options.slice(0, 4);
    var ans = (typeof raw.answer === 'number' && isFinite(raw.answer) && raw.answer >= 0 && raw.answer < options.length) ? Math.floor(raw.answer) : null;
    return { question: normSpace(raw.question || ''), options: options, answer: ans, why: plain(raw.why || '') };
  }

  function normalizeItems(rawList, max, lesson) {
    var out = [];
    if (!Array.isArray(rawList)) return out;
    rawList.forEach(function (it) {
      var label = '', detail = '', x = null, y = null;
      if (typeof it === 'string') label = normSpace(it);
      else if (isObj(it)) {
        label = normSpace(it.label || it.name || it.title || it.part || '');
        detail = plain(it.detail || it.note || it.text || it.description || '');
        if (typeof it.x === 'number' && isFinite(it.x)) x = it.x;
        if (typeof it.y === 'number' && isFinite(it.y)) y = it.y;
      }
      if (!label) return;
      if (max && out.length >= max) return;
      if (!detail) detail = searchStoryListLesson(lesson, label);
      out.push({ label: label, detail: detail, x: x, y: y });
    });
    return out;
  }

  function searchStoryListLesson(lesson, label) {
    var key = labelKey(label);
    if (!key || !lesson) return '';
    var h = lesson.hotspots;
    if (h && typeof h === 'object') {
      for (var k in h) if (Object.prototype.hasOwnProperty.call(h, k) && labelKey(k) === key) return plain(h[k]);
    }
    return '';
  }

  function normalizeNotes(raw) {
    var out = [];
    if (Array.isArray(raw)) raw.forEach(function (n) { var t = normSpace(typeof n === 'string' ? n : (isObj(n) && (n.text || n.note || n.label) || '')); if (t) out.push(t); });
    else if (typeof raw === 'string' && normSpace(raw)) out.push(normSpace(raw));
    return out.slice(0, 12);
  }

  function matchItem(items, name) {
    var key = labelKey(name);
    if (!key || !items || !items.length) return null;
    var i, it;
    for (i = 0; i < items.length; i++) if (items[i].key === key) return items[i];
    var nt = tokensOf(name);
    if (!nt.length) return null;
    var best = null, bestScore = 0;
    for (i = 0; i < items.length; i++) {
      it = items[i];
      var lt = tokensOf(it.label);
      if (!lt.length) continue;
      var shared = 0;
      lt.forEach(function (t) { if (nt.indexOf(t) >= 0) shared++; });
      var fracL = shared / lt.length;
      var fracN = shared / nt.length;
      var score = 0;
      if (fracL >= 0.75 && (fracL >= 0.999 || lt.some(function (t) { return t.length >= 4 && nt.indexOf(t) >= 0; }))) score = fracL + 0.4;
      else if (fracN >= 0.75 && fracN >= 0.999) score = fracN + 0.2;
      if (score > bestScore) { bestScore = score; best = it; }
    }
    return bestScore > 0 ? best : null;
  }

  function normalizeMarks(raw) {
    var out = [];
    if (!Array.isArray(raw)) return out;
    raw.forEach(function (m, idx) {
      if (typeof m === 'string') { var t = normSpace(m); if (t) out.push({ n: idx + 1, label: t, note: '' }); return; }
      if (!isObj(m)) return;
      var n = Number(m.n);
      if (!isFinite(n) || n <= 0) n = idx + 1;
      var label = normSpace(m.label || m.title || m.name || ('Mark ' + n));
      var note = plain(m.note || m.detail || m.text || m.why || '');
      out.push({ n: Math.floor(n), label: label, note: note });
    });
    return out.slice(0, 12);
  }

  /* ------------------------------------------------------------------ *
   *  Label quiz engine (diagrams + plate)
   * ------------------------------------------------------------------ */

  function createQuizEngine(allItems) {
    var all = allItems.slice();
    var subset = all.map(function (x) { return x.key; });
    var answered = {};
    var stats = { correct: 0, total: 0, missed: [] };

    function find(key) {
      for (var i = 0; i < all.length; i++) if (all[i].key === key) return all[i];
      return null;
    }

    var eng = {
      all: all,
      find: find,
      start: function (keys) {
        if (keys && keys.length) subset = keys.filter(function (k) { return !!find(k); });
        else subset = all.map(function (x) { return x.key; });
        if (!subset.length) subset = all.map(function (x) { return x.key; });
        answered = {};
        stats = { correct: 0, total: 0, missed: [] };
        return eng;
      },
      has: function (key) { return subset.indexOf(key) >= 0; },
      subsetKeys: function () { return subset.slice(); },
      isAnswered: function (key) { return Object.prototype.hasOwnProperty.call(answered, key); },
      wasCorrect: function (key) { return answered[key] === true; },
      answeredCount: function () {
        var n = 0;
        subset.forEach(function (k) { if (Object.prototype.hasOwnProperty.call(answered, k)) n++; });
        return n;
      },
      total: function () { return subset.length; },
      isDone: function () { return subset.length > 0 && eng.answeredCount() >= subset.length; },
      nextKey: function () {
        for (var i = 0; i < subset.length; i++) if (!Object.prototype.hasOwnProperty.call(answered, subset[i])) return subset[i];
        return null;
      },
      stats: function () { return { correct: stats.correct, total: stats.total, missed: stats.missed.slice(0) }; },
      ask: function (key) {
        var it = find(key);
        if (!it) return null;
        var others = all.filter(function (x) { return x.key !== key; }).map(function (x) { return x.label; });
        var labels = [it.label];
        shuffle(others).forEach(function (o) {
          if (labels.length < 4 && labels.indexOf(o) < 0) labels.push(o);
        });
        var choices = shuffle(labels);
        var correctIdx = choices.indexOf(it.label);
        if (correctIdx < 0) { choices.unshift(it.label); correctIdx = 0; }
        return { key: key, label: it.label, choices: choices, correctIdx: correctIdx };
      },
      answer: function (key, choiceIdx, asked) {
        if (!asked || eng.isAnswered(key)) return null;
        var correct = choiceIdx === asked.correctIdx;
        answered[key] = correct;
        stats.total++;
        if (correct) stats.correct++;
        else stats.missed.push(find(key).label);
        return {
          correct: correct,
          item: find(key),
          stats: { correct: stats.correct, total: stats.total, missed: stats.missed.slice(0) },
          done: eng.isDone()
        };
      },
      retryKeys: function () {
        return subset.filter(function (k) { return answered[k] === false; });
      }
    };
    return eng;
  }

  /* ------------------------------------------------------------------ *
   *  Speech helpers (sequential TTS + speech recognition)
   * ------------------------------------------------------------------ */

  function speakAndWait(text, isAborted) {
    return new Promise(function (resolve) {
      var done = false;
      var start = Date.now();
      var words = normSpace(text).split(/\s+/).filter(Boolean).length;
      var est = Math.max(1500, Math.min(16000, words * 330 + 800));
      var minHold = Math.max(800, Math.min(1700, est * 0.45));
      var safety = 0, quick = 0;

      function cleanup() {
        if (safety) { clearTimeout(safety); safety = 0; }
        if (quick) { clearTimeout(quick); quick = 0; }
      }
      function finish() {
        if (done) return;
        done = true;
        cleanup();
        resolve();
      }
      if (typeof isAborted === 'function' && isAborted()) { finish(); return; }
      safety = setTimeout(finish, est + 1800);

      var Z = ZL();
      var p;
      try {
        if (Z && typeof Z.speak === 'function') {
          p = Z.speak(text, {});
          if (!p || typeof p.then !== 'function') {
            quick = setTimeout(finish, est);
          } else {
            p.then(function () {
              setTimeout(finish, Math.max(0, minHold - (Date.now() - start)));
            }, function () {
              setTimeout(finish, Math.max(0, minHold - (Date.now() - start)));
            });
          }
        } else if (window.speechSynthesis && typeof window.SpeechSynthesisUtterance === 'function') {
          var u = new window.SpeechSynthesisUtterance(text);
          u.onend = finish;
          u.onerror = finish;
          window.speechSynthesis.speak(u);
        } else {
          quick = setTimeout(finish, Math.min(est, minHold + 600));
        }
      } catch (e) {
        quick = setTimeout(finish, Math.min(est, minHold + 600));
      }
    });
  }

  function makeSpeechOnce(onText, onState) {
    var SR = null;
    try { SR = window.SpeechRecognition || window.webkitSpeechRecognition || null; } catch (e) { SR = null; }
    if (!SR) return null;
    try {
      var rec = new SR();
      rec.lang = (document.documentElement && document.documentElement.lang) || 'en-US';
      rec.interimResults = true;
      rec.continuous = false;
      rec.maxAlternatives = 1;
      var finished = false;
      rec.onresult = function (ev) {
        var t = '';
        try {
          for (var i = ev.resultIndex || 0; i < ev.results.length; i++) {
            t += ev.results[i][0].transcript || '';
          }
        } catch (e) {}
        if (onText) { try { onText(t); } catch (e) {} }
      };
      rec.onerror = function (e) {
        if (!finished) { finished = true; if (onState) { try { onState('error', e && e.error); } catch (er) {} } }
      };
      rec.onend = function () {
        if (!finished) { finished = true; if (onState) { try { onState('end'); } catch (er) {} } }
      };
      rec.start();
      if (onState) { try { onState('start'); } catch (e) {} }
      return {
        stop: function () { try { rec.stop(); } catch (e) {} },
        abort: function () { finished = true; try { rec.abort(); } catch (e) {} }
      };
    } catch (e) {
      return null;
    }
  }

  /* ------------------------------------------------------------------ *
   *  SVG label extraction + hotspot layer
   * ------------------------------------------------------------------ */

  function svgBox(svg) {
    try {
      var vb = svg.viewBox && svg.viewBox.baseVal;
      if (vb && vb.width > 0 && vb.height > 0) return { x: vb.x || 0, y: vb.y || 0, width: vb.width, height: vb.height };
    } catch (e) {}
    var a = String(svg.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number);
    if (a.length === 4 && a[2] > 0 && a[3] > 0) return { x: a[0], y: a[1], width: a[2], height: a[3] };
    return { x: 0, y: 0, width: 640, height: 360 };
  }

  function labelTextOf(t) {
    var tsp = qsa('tspan', t);
    if (tsp.length > 1) {
      var parts = tsp.map(function (s) { return normSpace(s.textContent); }).filter(Boolean);
      if (parts.length) return normSpace(parts.join(' '));
    }
    return normSpace(t.textContent);
  }

  function labelBox(t, label) {
    var fs = 12;
    try {
      var cs = window.getComputedStyle(t);
      fs = parseFloat(cs.fontSize) || parseFloat(t.getAttribute('font-size')) || 12;
    } catch (e) { fs = parseFloat(t.getAttribute('font-size')) || 12; }
    if (!isFinite(fs) || fs <= 0) fs = 12;
    var b = null;
    try { b = t.getBBox(); } catch (e) { b = null; }
    if (b && isFinite(b.width) && isFinite(b.height) && b.width > 0.3 && b.height > 0.3) {
      return { x: b.x, y: b.y, width: b.width, height: b.height };
    }
    var x = parseFloat(t.getAttribute('x'));
    if (!isFinite(x)) x = 0;
    var y = parseFloat(t.getAttribute('y'));
    if (!isFinite(y)) y = fs;
    var anchor = t.getAttribute('text-anchor') || '';
    try { anchor = window.getComputedStyle(t).textAnchor || anchor; } catch (e) {}
    var w = Math.max(fs * 0.56 * String(label).length, fs);
    var h = Math.max(fs * 1.1, 6);
    var bx = x;
    if (anchor === 'middle') bx = x - w / 2;
    else if (anchor === 'end') bx = x - w;
    return { x: bx, y: y - h * 0.85, width: w, height: h };
  }

  function inHiddenDefs(node) {
    try { return !!(node.closest && node.closest('defs,marker,pattern,clipPath,mask,symbol,.zl-hotspot-layer')); } catch (e) { return false; }
  }

  function collectLabels(svg) {
    var items = [];
    var seen = {};
    function add(label, node, box) {
      label = normSpace(label);
      if (!label || label.length > 80) return;
      var key = labelKey(label);
      if (!key) return;
      if (seen[key]) { seen[key].els.push(node); return; }
      var item = { key: key, label: label, els: [node], box: box, n: items.length + 1, ring: null, hit: null };
      seen[key] = item;
      items.push(item);
    }
    var texts = qsa('text', svg);
    for (var i = 0; i < texts.length && items.length < 24; i++) {
      var t = texts[i];
      if (inHiddenDefs(t)) continue;
      var label = labelTextOf(t);
      if (!label) continue;
      add(label, t, labelBox(t, label));
    }
    if (!items.length) {
      var titles = qsa('title', svg);
      for (var j = 0; j < titles.length && items.length < 16; j++) {
        var ti = titles[j];
        var parent = ti.parentNode;
        if (!parent || parent === svg || typeof parent.getBBox !== 'function') continue;
        if (inHiddenDefs(parent)) continue;
        var lab = normSpace(ti.textContent);
        if (!lab || lab.length > 80) continue;
        var bb = null;
        try { bb = parent.getBBox(); } catch (e) { bb = null; }
        if (!bb || !isFinite(bb.width) || bb.width <= 0.5 || bb.height <= 0.5) continue;
        add(lab, parent, { x: bb.x, y: bb.y, width: bb.width, height: bb.height });
      }
    }
    return items;
  }

  function stepsFromVisual(visual) {
    var out = [];
    if (!visual || !Array.isArray(visual.steps)) return out;
    visual.steps.forEach(function (s) {
      if (!s) return;
      if (typeof s === 'string') { var t = normSpace(s); if (t) out.push({ label: t, detail: '' }); return; }
      if (isObj(s)) {
        var lab = normSpace(s.label || s.title || s.name || s.step || '');
        var det = normSpace(s.detail || s.text || s.note || s.detail_text || '');
        if (lab || det) out.push({ label: lab, detail: det });
      }
    });
    return out.slice(0, 14);
  }

  function stepsForLesson(lesson, st) {
    var v = visualFor(lesson);
    var out = stepsFromVisual(v);
    if (!out.length && st && st.items && st.items.length) {
      out = st.items.map(function (it) { return { label: it.label, detail: hotspotDesc(lesson, it.label) }; });
    }
    return out.slice(0, 14);
  }

  function explainContextFor(row, item, origLabel) {
    var lesson = row ? lessonFor(row) : null;
    var desc = hotspotDesc(lesson, item ? item.label : '');
    var parts = [item ? ('Part: ' + item.label) : 'Figure'];
    if (desc) parts.push(desc);
    if (lesson && lesson.objective) parts.push('Objective: ' + plain(lesson.objective));
    if (origLabel) parts.push('Diagram: ' + origLabel);
    return truncate(parts.join('. '), 700);
  }

  function explainPartInto(part, context, outEl, onDone) {
    if (!outEl) return;
    outEl.textContent = '';
    var load = el('p', 'zlv-feedback', 'Asking Zivo about this part...');
    outEl.appendChild(load);
    zapi('hotspot_explain', { part: part, context: context || '' }).then(function (res) {
      outEl.textContent = '';
      var title = res && res.title ? plain(res.title) : part;
      var explanation = res && res.explanation ? plain(res.explanation) : '';
      var why = res && res.why ? plain(res.why) : '';
      if (!explanation && !why) {
        outEl.appendChild(el('p', 'zlv-feedback', 'The explainer could not be reached just now.'));
        outEl.appendChild(mkBtn('Ask Zivo about this part', 'zlv-btn zl-ask-part', function () {
          zask('Explain the part "' + part + '" in this diagram and why it matters.');
        }));
        return;
      }
      var box = el('div', 'zl-explain-box');
      if (title) box.appendChild(el('div', 'zl-explain-title', title));
      if (explanation) box.appendChild(el('p', 'zl-explain-text', explanation));
      if (why) {
        var w = el('p', 'zl-explain-why');
        w.appendChild(el('strong', null, 'Why it matters: '));
        w.appendChild(document.createTextNode(why));
        box.appendChild(w);
      }
      outEl.appendChild(box);
      if (typeof onDone === 'function') { try { onDone(); } catch (e) {} }
    });
  }

  /* ------------------------------------------------------------------ *
   *  Global voice-synced visual narration
   * ------------------------------------------------------------------ */

  var sync = {
    active: false, timer: 0, card: null, st: null, phases: [], tokens: 0,
    lastIdx: -1, startedAt: 0, waitTicks: 0, pausedTicks: 0, latestKey: null, lit: {}
  };

  function currentAudioRow() {
    try {
      var ae = document.activeElement;
      var r = ae && ae.closest ? ae.closest('.msg.ai') : null;
      if (r && qs('.diagram-card:not(.diagram-pending)', r)) return r;
    } catch (e) {}
    var rows = qsa('#thread .msg.ai');
    for (var i = rows.length - 1; i >= 0; i--) {
      if (qs('.diagram-card:not(.diagram-pending)', rows[i])) return rows[i];
    }
    return rows.length ? rows[rows.length - 1] : null;
  }

  function findPhraseAt(tokens, phraseTokens) {
    if (!phraseTokens.length || tokens.length < phraseTokens.length) return -1;
    for (var i = 0; i + phraseTokens.length <= tokens.length; i++) {
      var ok = true;
      for (var j = 0; j < phraseTokens.length; j++) {
        if (tokens[i + j] !== phraseTokens[j]) { ok = false; break; }
      }
      if (ok) return i;
    }
    return -1;
  }

  function stopSync(clearLights) {
    if (sync.timer) { clearInterval(sync.timer); sync.timer = 0; }
    sync.active = false;
    var st = sync.st;
    if (st) {
      if (st.captionEl && sync.keepCaption !== true) { st.captionEl.hidden = true; st.captionEl.textContent = ''; }
      if (clearLights) {
        if (typeof st.clearLits === 'function') { try { st.clearLits(); } catch (e) {} }
      }
    }
    sync.card = null;
    sync.st = null;
    sync.phases = [];
    sync.tokens = 0;
    sync.lastIdx = -1;
    sync.startedAt = 0;
    sync.waitTicks = 0;
    sync.pausedTicks = 0;
    sync.latestKey = null;
    sync.lit = {};
    sync.keepCaption = false;
  }

  function startVoiceSync() {
    try { stopSync(true); } catch (e) {}
    var row = currentAudioRow();
    if (!row) return;
    var card = qs('.diagram-card:not(.diagram-pending)', row);
    if (!card) return;
    var st = cardStates.get(card) || enhanceDiagram(card, row);
    if (!st || !st.items || !st.items.length) return;
    var narration = row._replyText || (qs('.ai-text', row) && qs('.ai-text', row).textContent) || '';
    var tk = textTokens(narration);
    if (tk.length < 2) return;
    var phases = [];
    st.items.forEach(function (it) {
      var pt = textTokens(it.label);
      if (!pt.length) return;
      var at = findPhraseAt(tk, pt);
      if (at >= 0) phases.push({ item: it, at: at, len: pt.length });
    });
    if (!phases.length) return;
    phases.sort(function (a, b) { return a.at - b.at; });
    sync.phases = phases;
    sync.tokens = tk.length;
    sync.card = card;
    sync.st = st;
    sync.active = true;
    sync.lastIdx = -1;
    sync.startedAt = 0;
    sync.waitTicks = 0;
    sync.pausedTicks = 0;
    sync.latestKey = null;
    sync.lit = {};
    sync.timer = setInterval(syncTick, 140);
  }

  function syncTick() {
    if (!sync.active || !sync.st) { stopSync(false); return; }
    var st = sync.st;
    var au = getAudioEl();
    var now = Date.now();
    var idx = 0;
    var hasAudio = false;
    if (au) {
      var dur = Number(au.duration);
      var cur = Number(au.currentTime);
      if (isFinite(dur) && dur > 0 && cur > 0) {
        hasAudio = true;
        idx = Math.floor(clamp(cur / dur, 0, 1) * sync.tokens);
        if (au.paused) {
          sync.pausedTicks++;
          if (sync.pausedTicks > 240) { stopSync(false); return; }
        } else {
          sync.pausedTicks = 0;
        }
        if (au.ended || (isFinite(dur) && cur >= dur - 0.03)) { idx = sync.tokens; }
      } else if (au.paused) {
        sync.waitTicks++;
        if (sync.waitTicks > 28) { stopSync(false); return; }
        return;
      } else {
        hasAudio = true;
      }
    }
    if (!hasAudio) {
      if (!sync.startedAt) sync.startedAt = now;
      var elapsed = now - sync.startedAt;
      var est = Math.max(5000, sync.tokens * 330);
      idx = Math.floor(clamp(elapsed / est, 0, 1) * sync.tokens);
      if (elapsed > est + 4000) { stopSync(false); return; }
    }
    if (idx === sync.lastIdx) return;
    sync.lastIdx = idx;
    var latest = null;
    for (var i = 0; i < sync.phases.length; i++) {
      var ph = sync.phases[i];
      var on = idx > ph.at;
      if (on) latest = ph;
      if (!!sync.lit[ph.item.key] !== on) {
        sync.lit[ph.item.key] = on;
        try { st.setLit(ph.item, on); } catch (e) {}
      }
    }
    if (latest && sync.latestKey !== latest.item.key) {
      sync.latestKey = latest.item.key;
      var lesson = lessonFor(currentAudioRow());
      var desc = hotspotDesc(lesson, latest.item.label);
      if (st.captionEl) {
        st.captionEl.hidden = false;
        st.captionEl.textContent = '';
        st.captionEl.appendChild(el('span', 'zl-cap-idx', 'Now: '));
        st.captionEl.appendChild(el('span', 'zl-cap-label', latest.item.label));
        if (desc) st.captionEl.appendChild(document.createTextNode(' - ' + truncate(desc, 90)));
      }
      try { st.setActive(latest.item); } catch (e) {}
    }
    if (idx >= sync.tokens) {
      stopSync(false);
    }
  }

  function installPlayAnswerWrapper() {
    if (typeof window.playAnswer !== 'function' || window.__zivoVisualPlayWrapped) return false;
    var orig = window.playAnswer;
    window.__zivoVisualPlayWrapped = true;
    window.playAnswer = function () {
      var res;
      try {
        res = orig.apply(this, arguments);
      } finally {
        try { startVoiceSync(); } catch (e) {}
      }
      return res;
    };
    return true;
  }

  /* ------------------------------------------------------------------ *
   *  Diagram enhancement: Tap-a-Part + tools + quiz + walkthrough
   * ------------------------------------------------------------------ */

  function enhanceDiagram(card, row) {
    if (!card || !card.classList || card.classList.contains('diagram-pending')) return null;
    var svg = null;
    for (var ci = 0; ci < card.children.length; ci++) {
      if (card.children[ci].namespaceURI === SVG_NS && card.children[ci].localName === 'svg') { svg = card.children[ci]; break; }
    }
    if (!svg) svg = qs('svg', card);
    if (!svg) return null;
    var existing = cardStates.get(card);
    if (existing && existing.svg === svg) return existing;
    if (existing && typeof existing.destroy === 'function') { try { existing.destroy(); } catch (e) {} }

    if (!card.classList.contains('zl-enhanced')) card.classList.add('zl-enhanced');

    var sbox = svgBox(svg);
    var items = collectLabels(svg);
    items.forEach(function (it, idx) { it.n = idx + 1; });

    var layer = mkSvg('g', { 'class': 'zl-hotspot-layer' });
    items.forEach(function (it) {
      var pad = Math.max(4, Math.min(10, it.box.height * 0.22));
      var rx = it.box.x - pad, ry = it.box.y - pad;
      var rw = it.box.width + pad * 2, rh = it.box.height + pad * 2;
      var ring = mkSvg('rect', { 'class': 'zl-ring', x: rx, y: ry, width: rw, height: rh, rx: 7, ry: 7 });
      var hit = mkSvg('rect', {
        'class': 'zl-hit', x: rx, y: ry, width: rw, height: rh, rx: 7, ry: 7,
        fill: 'transparent', 'fill-opacity': '0', 'pointer-events': 'all',
        tabindex: '0', role: 'button', focusable: 'true',
        'aria-label': 'Explore part: ' + it.label, 'data-zl-key': it.key
      });
      layer.appendChild(ring);
      layer.appendChild(hit);
      it.ring = ring;
      it.hit = hit;
      it.els.forEach(function (e) {
        if (e.classList && e.localName === 'text') e.classList.add('zlv-label');
      });
    });
    if (items.length) svg.appendChild(layer);
    var origLabel = svg.getAttribute('aria-label') || '';
    try {
      if (svg.getAttribute('role') !== 'group') svg.setAttribute('role', 'group');
      var al = 'Interactive diagram' + (origLabel ? ': ' + origLabel : '') + '. ' + (items.length ? 'Tap any part to explore it.' : '');
      svg.setAttribute('aria-label', al);
    } catch (e) {}

    var hint = null, caption = null, pop = null, tools = null, whyBox = null;
    var walkBtn = null, hideBtn = null, quizBtn = null, partBtn = null, whyBtn = null;
    var walk = { active: false, aborted: false, token: 0 };
    var playingWalk = null;

    var engine = createQuizEngine(items.map(function (it) { return { key: it.key, label: it.label }; }));

    var st = {
      svg: svg, svgBox: sbox, items: items, layer: layer, card: card, row: row,
      mode: 'explore', activeKey: null, origLabel: origLabel,
      captionEl: null, pop: null,
      destroy: function () {
        try { stopWalkInternal(); } catch (e) {}
        [hint, caption, pop, tools].forEach(function (n) { if (n && n.parentNode) n.parentNode.removeChild(n); });
        if (layer && layer.parentNode) layer.parentNode.removeChild(layer);
        if (card.classList) { card.classList.remove('zl-quiz-mode'); }
        cardStates.delete(card);
      }
    };

    function itemByKey(key) {
      for (var i = 0; i < items.length; i++) if (items[i].key === key) return items[i];
      return null;
    }
    function setHitLabels() {
      items.forEach(function (it) {
        if (!it.hit) return;
        if (st.mode === 'quiz') it.hit.setAttribute('aria-label', 'Part ' + it.n + ': tap to name it');
        else it.hit.setAttribute('aria-label', 'Explore part: ' + it.label);
      });
    }
    function setActive(item) {
      items.forEach(function (x) {
        if (x.ring) x.ring.classList.toggle('is-active', x === item);
      });
      st.activeKey = item ? item.key : null;
    }
    function markRevealed(item) {
      if (!item) return;
      item.els.forEach(function (e) { if (e.classList) e.classList.add('zl-revealed'); });
    }
    function clearRevealed() {
      items.forEach(function (it) { it.els.forEach(function (e) { if (e.classList) e.classList.remove('zl-revealed'); }); });
    }
    function setLit(item, on) {
      if (!item) return;
      item.els.forEach(function (e) {
        if (!e.classList) return;
        e.classList.toggle('zl-lit', !!on);
        if (!on) e.classList.remove('zl-current');
      });
      if (item.ring) item.ring.classList.toggle('is-lit', !!on);
      if (on) {
        items.forEach(function (x) {
          if (x !== item) x.els.forEach(function (e) { if (e.classList) e.classList.remove('zl-current'); });
        });
        item.els.forEach(function (e) { if (e.classList) e.classList.add('zl-current'); });
      } else {
        item.els.forEach(function (e) { if (e.classList) e.classList.remove('zl-current'); });
      }
    }
    function clearLits() {
      items.forEach(function (it) { setLit(it, false); });
      items.forEach(function (x) { if (x.ring) x.ring.classList.remove('is-lit'); });
    }

    function renderQuizHome() {
      pop.hidden = false;
      pop.textContent = '';
      pop.appendChild(el('div', 'zlv-kicker', 'Label quiz'));
      pop.appendChild(el('div', 'zl-pop-title', 'Tap an outlined part, then name it'));
      pop.appendChild(el('p', 'zl-pop-desc', 'Labels are hidden. Pick a part to answer. Progress: ' + engine.answeredCount() + ' of ' + engine.total() + '.'));
      var r = el('div', 'zl-row');
      r.appendChild(mkBtn('Exit quiz', 'zlv-btn zl-pop-close', function () { exitQuiz(); }));
      pop.appendChild(r);
    }

    function renderQuizSummary() {
      if (st.mode !== 'quiz') return;
      var stats = engine.stats();
      pop.hidden = false;
      pop.textContent = '';
      pop.appendChild(el('div', 'zlv-kicker', 'Label quiz'));
      pop.appendChild(el('div', 'zl-pop-title', 'You named ' + stats.correct + ' of ' + stats.total + ' parts.'));
      setActive(null);
      if (stats.missed.length) {
        var p = el('p', 'zl-pop-desc');
        p.appendChild(el('strong', null, 'Still to practise: '));
        p.appendChild(document.createTextNode(stats.missed.join(', ')));
        pop.appendChild(p);
      } else if (stats.total > 0) {
        pop.appendChild(el('p', 'zl-pop-desc', 'Every part named correctly. Try another diagram or ask Zivo for a harder one.'));
      }
      var r = el('div', 'zl-row');
      if (stats.missed.length) {
        r.appendChild(mkBtn('Retry missed', 'zlv-btn is-primary zl-quiz-retry', function () { startQuiz(engine.retryKeys()); }));
      }
      r.appendChild(mkBtn('Exit quiz', 'zlv-btn zl-pop-close', function () { exitQuiz(); }));
      r.appendChild(mkBtn('Ask Zivo to quiz me again', 'zlv-btn', function () {
        zask('Quiz me again on the labelled parts of this diagram, one at a time, and explain each part as I go.');
      }));
      pop.appendChild(r);
    }

    function renderQuizAnswered(item, wasCorrect) {
      var lesson = lessonFor(row);
      var desc = hotspotDesc(lesson, item.label);
      markRevealed(item);
      setActive(item);
      pop.hidden = false;
      pop.textContent = '';
      pop.appendChild(el('div', 'zlv-kicker', 'Label quiz'));
      pop.appendChild(el('div', 'zl-pop-title', item.label));
      pop.appendChild(el('p', 'zlv-feedback ' + (wasCorrect ? 'is-good' : 'is-bad'), wasCorrect ? 'You named this one correctly.' : 'This part is ' + item.label + '.'));
      if (desc) pop.appendChild(el('p', 'zl-pop-desc', desc));
      var r = el('div', 'zl-row');
      if (engine.isDone()) {
        r.appendChild(mkBtn('See score', 'zlv-btn is-primary zl-quiz-done', function () { renderQuizSummary(); }));
      } else {
        r.appendChild(mkBtn('Next part', 'zlv-btn is-primary zl-quiz-next', function () {
          var nk = engine.nextKey();
          var ni = nk ? itemByKey(nk) : null;
          if (ni) { openQuizQuestion(ni); try { ni.hit.focus(); } catch (e) {} }
          else renderQuizSummary();
        }));
      }
      r.appendChild(mkBtn('Exit quiz', 'zlv-btn zl-pop-close', function () { exitQuiz(); }));
      pop.appendChild(r);
    }

    function openQuizQuestion(item) {
      if (!item || st.mode !== 'quiz') return;
      stopWalkInternal();
      if (engine.isDone()) { renderQuizSummary(); return; }
      if (engine.isAnswered(item.key)) { renderQuizAnswered(item, engine.wasCorrect(item.key)); return; }
      setActive(item);
      var asked = engine.ask(item.key);
      if (!asked) return;
      var lesson = lessonFor(row);
      var desc = hotspotDesc(lesson, item.label);
      pop.hidden = false;
      pop.textContent = '';
      pop.appendChild(el('div', 'zlv-kicker', 'Label quiz - ' + (engine.answeredCount() + 1) + ' of ' + engine.total()));
      pop.appendChild(el('div', 'zl-pop-title', 'Which part is this?'));
      var opts = el('div', 'zl-opts');
      var btns = [];
      var fb = el('p', 'zlv-feedback');
      fb.hidden = true;
      var descEl = el('p', 'zl-pop-desc');
      descEl.hidden = true;
      var afterRow = el('div', 'zl-row');
      asked.choices.forEach(function (choice, idx) {
        var b = mkBtn(choice, 'zlv-opt zl-quiz-opt', function () {
          var res = engine.answer(item.key, idx, asked);
          if (!res) return;
          markRevealed(item);
          btns.forEach(function (x, j) {
            x.disabled = true;
            x.classList.toggle('is-correct', j === asked.correctIdx);
            x.classList.toggle('is-wrong', j === idx && !res.correct);
            x.classList.toggle('is-chosen', j === idx);
          });
          zapi('label_quiz_result', { correct: res.stats.correct, total: res.stats.total, missed: res.stats.missed.slice(0, 12) });
          fb.hidden = false;
          fb.textContent = res.correct ? 'Correct.' : ('Not quite. This part is ' + item.label + '.');
          fb.className = 'zlv-feedback ' + (res.correct ? 'is-good' : 'is-bad');
          if (desc) { descEl.hidden = false; descEl.textContent = desc; }
          afterRow.textContent = '';
          if (res.done) {
            afterRow.appendChild(mkBtn('See score', 'zlv-btn is-primary zl-quiz-done', function () { renderQuizSummary(); }));
          } else {
            afterRow.appendChild(mkBtn('Next part', 'zlv-btn is-primary zl-quiz-next', function () {
              var nk = engine.nextKey();
              var ni = nk ? itemByKey(nk) : null;
              if (ni) { openQuizQuestion(ni); try { ni.hit.focus(); } catch (e) {} }
              else renderQuizSummary();
            }));
          }
          afterRow.appendChild(mkBtn('Exit quiz', 'zlv-btn zl-pop-close', function () { exitQuiz(); }));
        }, { 'aria-label': choice });
        btns.push(b);
        opts.appendChild(b);
      });
      pop.appendChild(opts);
      pop.appendChild(fb);
      pop.appendChild(descEl);
      pop.appendChild(afterRow);
    }

    function syncModeUI() {
      if (hideBtn) {
        hideBtn.textContent = st.mode === 'quiz' ? 'Show labels' : 'Hide labels';
        hideBtn.setAttribute('aria-pressed', st.mode === 'quiz' ? 'true' : 'false');
      }
      if (quizBtn) quizBtn.textContent = st.mode === 'quiz' ? 'Exit quiz' : 'Label quiz';
    }

    function startQuiz(keys) {
      if (!items.length) return;
      stopWalkInternal();
      var retry = keys && keys.length ? keys : null;
      if (retry) {
        engine.start(retry);
        items.forEach(function (it) {
          if (!engine.has(it.key)) {
            it.els.forEach(function (e) { if (e.classList) e.classList.add('zl-revealed'); });
          } else {
            it.els.forEach(function (e) { if (e.classList) e.classList.remove('zl-revealed'); });
          }
        });
      } else {
        clearRevealed();
        engine.start(null);
      }
      engine.start(retry || null);
      st.mode = 'quiz';
      card.classList.add('zl-quiz-mode');
      setHitLabels();
      syncModeUI();
      setActive(null);
      renderQuizHome();
      var firstKey = engine.nextKey();
      var first = firstKey ? itemByKey(firstKey) : null;
      if (first && first.hit) {
        try {
          var cs = window.getComputedStyle(first.hit);
          if (cs && cs.pointerEvents !== 'none') first.hit.focus({ preventScroll: true });
        } catch (e) {}
      }
    }

    function exitQuiz() {
      if (st.mode !== 'quiz') return;
      st.mode = 'explore';
      card.classList.remove('zl-quiz-mode');
      clearRevealed();
      setHitLabels();
      syncModeUI();
      if (pop) { pop.hidden = true; pop.textContent = ''; }
      setActive(null);
    }

    function explainItem(item, btn) {
      var out = qs('.zl-explain-out', pop);
      if (!out || !item) return;
      if (btn) { btn.disabled = true; btn.textContent = 'Explaining...'; }
      var ctx = explainContextFor(row, item, origLabel);
      zapi('hotspot_explain', { part: item.label, context: ctx }).then(function (res) {
        if (btn) { btn.disabled = false; btn.textContent = 'Explain'; }
        out.textContent = '';
        var title = res && res.title ? plain(res.title) : item.label;
        var explanation = res && res.explanation ? plain(res.explanation) : '';
        var why = res && res.why ? plain(res.why) : '';
        if (!explanation && !why) {
          out.appendChild(el('p', 'zlv-feedback', 'The explainer could not be reached just now.'));
          out.appendChild(mkBtn('Ask Zivo about this part', 'zlv-btn zl-ask-part', function () {
            zask('Explain the part "' + item.label + '" in this diagram and why it matters.');
          }));
          return;
        }
        var box = el('div', 'zl-explain-box');
        if (title) box.appendChild(el('div', 'zl-explain-title', title));
        if (explanation) box.appendChild(el('p', 'zl-explain-text', explanation));
        if (why) {
          var w = el('p', 'zl-explain-why');
          w.appendChild(el('strong', null, 'Why it matters: '));
          w.appendChild(document.createTextNode(why));
          box.appendChild(w);
        }
        out.appendChild(box);
      });
    }

    function showPopover(item) {
      if (!item) return;
      if (st.mode === 'quiz') { openQuizQuestion(item); return; }
      stopWalkInternal();
      setActive(item);
      var lesson = lessonFor(row);
      var desc = hotspotDesc(lesson, item.label);
      pop.hidden = false;
      pop.textContent = '';
      pop.appendChild(el('div', 'zlv-kicker', 'Part ' + item.n));
      pop.appendChild(el('div', 'zl-pop-title', item.label));
      var descEl = el('p', 'zl-pop-desc', desc || 'Tap Explain to ask Zivo what this part is and why it matters.');
      if (!desc) descEl.classList.add('is-muted');
      pop.appendChild(descEl);
      var actions = el('div', 'zl-row');
      var explainBtn = mkBtn('Explain', 'zlv-btn is-primary zl-explain-btn', function () { explainItem(item, explainBtn); });
      actions.appendChild(explainBtn);
      actions.appendChild(mkBtn('Ask Zivo', 'zlv-btn zl-ask-part', function () {
        zask('Explain the part labelled "' + item.label + '" in this diagram and why it matters.');
      }));
      actions.appendChild(mkBtn('Close', 'zlv-btn zl-pop-close', function () { pop.hidden = true; pop.textContent = ''; setActive(null); }));
      pop.appendChild(actions);
      pop.appendChild(el('div', 'zl-explain-out'));
    }

    function activateItem(item) {
      if (!item) return;
      if (st.mode === 'quiz') openQuizQuestion(item);
      else showPopover(item);
    }

    function stopWalkInternal() {
      if (walk.active || walk.aborted) {
        walk.active = false;
        walk.aborted = true;
        walk.token++;
        stopSpeech();
      }
      clearLits();
      if (caption) { caption.hidden = true; caption.textContent = ''; }
      if (walkBtn) walkBtn.textContent = 'Walk me through it';
      if (playingWalk) { playingWalk = false; }
      try { stopSync(false); } catch (e) {}
    }

    function finishWalk(token) {
      if (token !== walk.token) return;
      walk.active = false;
      walk.aborted = false;
      if (walkBtn) walkBtn.textContent = 'Walk me through it';
      if (caption) {
        caption.hidden = false;
        caption.textContent = 'Walkthrough complete. Tap a part to explore it, or try Hide labels.';
      }
    }

    function toggleWalk() {
      if (walk.active) { stopWalkInternal(); return; }
      if (!items.length) { ztoast('Nothing to walk through on this diagram yet.'); return; }
      var lesson = lessonFor(row);
      var steps = stepsForLesson(lesson, st);
      if (!steps.length) { ztoast('Nothing to walk through on this diagram yet.'); return; }
      try { stopSync(true); } catch (e) {}
      clearLits();
      setActive(null);
      walk.active = true;
      walk.aborted = false;
      walk.token++;
      var token = walk.token;
      if (walkBtn) walkBtn.textContent = 'Stop walkthrough';
      if (caption) caption.hidden = false;
      var idx = 0;
      function nextStep() {
        if (!walk.active || walk.aborted || token !== walk.token) return;
        if (idx >= steps.length) { finishWalk(token); return; }
        var step = steps[idx];
        var match = matchItem(items, step.label);
        if (caption) {
          caption.hidden = false;
          caption.textContent = '';
          caption.appendChild(el('span', 'zl-cap-idx', 'Step ' + (idx + 1) + ' of ' + steps.length + ': '));
          caption.appendChild(el('span', 'zl-cap-label', step.label || 'Part ' + (idx + 1)));
          if (step.detail) caption.appendChild(document.createTextNode(' - ' + step.detail));
        }
        if (match) { setActive(match); setLit(match, true); }
        else setActive(null);
        var speakTxt = truncate((step.label || '') + '. ' + (step.detail || ''), 700);
        speakAndWait(speakTxt, function () { return walk.aborted || token !== walk.token; }).then(function () {
          if (!walk.active || walk.aborted || token !== walk.token) return;
          idx++;
          nextStep();
        });
      }
      nextStep();
    }

    function toggleWhy() {
      if (!whyBox) return;
      var lesson = lessonFor(row);
      var why = lesson && lesson.why ? plain(lesson.why) : '';
      if (!why) {
        var v = visualFor(lesson);
        why = v ? 'Zivo picked this view so the parts and how they connect are easy to see together.' : 'Zivo picked a diagram because it makes the parts and their links easy to see at a glance.';
      }
      whyBox.textContent = why;
      whyBox.hidden = !whyBox.hidden ? true : false;
      if (whyBtn) whyBtn.setAttribute('aria-pressed', whyBox.hidden ? 'false' : 'true');
    }

    /* hint + caption + popover + tools */
    hint = el('div', 'zl-hint');
    if (items.length) {
      hint.appendChild(el('span', 'zl-hint-dot', ''));
      hint.appendChild(document.createTextNode('Tap any part to explore'));
    } else {
      hint = null;
    }
    caption = el('div', 'zl-sync-caption');
    caption.hidden = true;
    caption.setAttribute('aria-live', 'polite');
    st.captionEl = caption;

    pop = el('div', 'zlv-pop');
    pop.hidden = true;
    pop.setAttribute('role', 'region');
    pop.setAttribute('aria-label', 'Diagram part details');
    st.pop = pop;

    tools = el('div', 'zl-diagram-tools');
    var primary = el('div', 'zl-tools-row');
    if (items.length) {
      walkBtn = mkBtn('Walk me through it', 'zlv-btn zl-walk-btn', function () { toggleWalk(); }, { 'aria-label': 'Walk me through this diagram' });
      primary.appendChild(walkBtn);
      hideBtn = mkBtn('Hide labels', 'zlv-btn zl-toggle-labels', function () {
        if (st.mode === 'quiz') exitQuiz(); else startQuiz(null);
      }, { 'aria-pressed': 'false' });
      primary.appendChild(hideBtn);
      quizBtn = mkBtn('Label quiz', 'zlv-btn zl-quiz-btn', function () {
        if (st.mode === 'quiz') exitQuiz(); else startQuiz(null);
      });
      primary.appendChild(quizBtn);
      partBtn = mkBtn('Ask about a part', 'zlv-btn zl-part-picker', function () {
        if (items[0] && items[0].hit) { try { items[0].hit.focus(); } catch (e) {} }
        showPopover(items[0]);
        ztoast('Pick any part on the diagram to explore it.');
      }, { 'aria-label': 'Ask about a part' });
      primary.appendChild(partBtn);
    }
    tools.appendChild(primary);

    var ways = el('div', 'zl-ways');
    ways.appendChild(el('span', 'zl-ways-label', 'Another way:'));
    WAYS.forEach(function (w) {
      ways.appendChild(mkBtn(w, 'zlv-chip zl-way-chip', function () {
        zask('Show me the same idea in another visual form: a ' + w.toLowerCase() + '. Keep the same key parts and add one line on why this view fits.');
      }, { 'aria-label': 'Show me this as a ' + w.toLowerCase() }));
    });
    whyBtn = mkBtn('Why this view?', 'zlv-chip zl-why-btn', function () { toggleWhy(); }, { 'aria-pressed': 'false' });
    ways.appendChild(whyBtn);
    tools.appendChild(ways);

    whyBox = el('div', 'zlv-why');
    whyBox.hidden = true;
    tools.appendChild(whyBox);

    if (hint) card.appendChild(hint);
    card.appendChild(caption);
    card.appendChild(pop);
    card.appendChild(tools);

    function onLayerActivate(e) {
      var target = e.target;
      var hit = target && target.closest ? target.closest('.zl-hit') : null;
      if (!hit) return;
      var key = hit.getAttribute('data-zl-key');
      var item = itemByKey(key);
      if (!item) return;
      if (e.type === 'keydown') {
        if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
        e.preventDefault();
      }
      activateItem(item);
    }
    if (items.length) {
      layer.addEventListener('click', onLayerActivate);
      layer.addEventListener('keydown', onLayerActivate);
      layer.addEventListener('focusin', function (e) {
        var hit = e.target && e.target.closest ? e.target.closest('.zl-hit') : null;
        if (!hit) return;
        var item = itemByKey(hit.getAttribute('data-zl-key'));
        if (item && item.ring) item.ring.classList.add('is-focus');
      });
      layer.addEventListener('focusout', function (e) {
        var hit = e.target && e.target.closest ? e.target.closest('.zl-hit') : null;
        if (!hit) return;
        var item = itemByKey(hit.getAttribute('data-zl-key'));
        if (item && item.ring) item.ring.classList.remove('is-focus');
      });
      items.forEach(function (it) {
        it.els.forEach(function (e) {
          if (e.localName === 'text') {
            e.style.cursor = 'pointer';
            e.addEventListener('click', function () { activateItem(it); });
          }
        });
      });
    }

    st.setActive = setActive;
    st.setLit = setLit;
    st.clearLits = clearLits;
    st.focusLabel = function (name) {
      var item = matchItem(items, name);
      if (!item) return null;
      setActive(item);
      setLit(item, true);
      return item;
    };
    st.startQuiz = function () {
      if (st.mode !== 'quiz') startQuiz(null);
      else { try { renderQuizHome(); } catch (e) {} }
    };
    st.exitQuiz = exitQuiz;
    st.showPopover = showPopover;
    st.getMode = function () { return st.mode; };
    st.clearActive = function () { setActive(null); };
    st.highlightRegion = function (x, y) {
      try {
        var old = qs('.zl-region-ring', svg);
        if (old && old.parentNode) old.parentNode.removeChild(old);
        var px, py;
        var bx = sbox.x, by = sbox.y, bw = sbox.width, bh = sbox.height;
        if (Math.abs(x) <= 1 && Math.abs(y) <= 1) { px = bx + x * bw; py = by + y * bh; }
        else if (Math.abs(x) <= 100 && Math.abs(y) <= 100 && bw > 0 && bh > 0) { px = bx + (x / 100) * bw; py = by + (y / 100) * bh; }
        else { px = bx + x; py = by + y; }
        var r = Math.max(10, Math.min(bw, bh) * 0.09);
        var ring = mkSvg('circle', { 'class': 'zl-region-ring', cx: px, cy: py, r: r });
        svg.appendChild(ring);
      } catch (e) {}
    };

    cardStates.set(card, st);
    return st;
  }

  function activeCard(row) {
    if (!row) return null;
    var rs = rowStateOf(row);
    if (rs.activeCard && rs.activeCard.isConnected && cardStates.has(rs.activeCard)) return rs.activeCard;
    var cards = qsa('.diagram-card:not(.diagram-pending)', row);
    rs.activeCard = cards.length ? cards[cards.length - 1] : null;
    return rs.activeCard;
  }

  function activeCardState(row) {
    var c = activeCard(row);
    return c ? cardStates.get(c) : null;
  }

  function focusLabelInRow(row, label) {
    var c = activeCard(row);
    var st = c ? cardStates.get(c) : null;
    if (!st || typeof st.focusLabel !== 'function') return null;
    return st.focusLabel(label);
  }

  function highlightRegionInRow(row, x, y) {
    var c = activeCard(row);
    var st = c ? cardStates.get(c) : null;
    if (!st || typeof st.highlightRegion !== 'function') return;
    st.highlightRegion(x, y);
  }

  /* ------------------------------------------------------------------ *
   *  Panel helpers
   * ------------------------------------------------------------------ */

  function panelHead(kicker, title, extra) {
    var head = el('div', 'zl-panel-head');
    var txt = el('div', 'zl-panel-head-txt');
    txt.appendChild(el('div', 'zlv-kicker', kicker));
    if (title) txt.appendChild(el('h4', 'zl-panel-title', title));
    head.appendChild(txt);
    if (extra) head.appendChild(extra);
    return head;
  }

  /* ------------------------------------------------------------------ *
   *  Explain This Figure layers
   * ------------------------------------------------------------------ */

  function mountFigurePanel(row, visual, lesson, fig) {
    if (!isObj(fig)) return null;
    var layers = [
      ['What you are seeing', fig.see],
      ['How to read it', fig.read],
      ['What it means', fig.means],
      ['The trap to watch', fig.trap]
    ];
    var haveLayer = layers.some(function (L) { return !!normSpace(L[1]); });
    var regions = normalizeItems(fig.regions, 10, lesson);
    if (!haveLayer && !regions.length) return null;

    var panel = el('section', 'zl-panel zl-figure');
    panel.setAttribute('aria-label', 'Explain this figure');
    var title = normSpace(fig.title || (visual && visual.title) || '');
    panel.appendChild(panelHead('Explain this figure', title || 'Look closely at the figure'));
    if (lesson && lesson.why) panel.appendChild(el('p', 'zl-why-line', 'Why this view: ' + plain(lesson.why)));

    var firstOpen = true;
    layers.forEach(function (L) {
      var txt = plain(L[1]);
      if (!txt) return;
      var d = document.createElement('details');
      d.className = 'zl-layer';
      if (firstOpen) { d.open = true; firstOpen = false; }
      var s = document.createElement('summary');
      s.textContent = L[0];
      d.appendChild(s);
      d.appendChild(el('p', 'zl-layer-text', txt));
      panel.appendChild(d);
    });

    if (regions.length) {
      panel.appendChild(el('div', 'zl-subhead', 'Tap a region to ask why'));
      var chips = el('div', 'zl-row zl-regions');
      var out = el('div', 'zl-region-out');
      out.hidden = true;
      out.setAttribute('aria-live', 'polite');
      var current = null;
      regions.forEach(function (rg) {
        var b = mkBtn(rg.label, 'zlv-chip zl-region-chip', function () {
          var wasOn = current === rg;
          qsa('.zl-region-chip', chips).forEach(function (x) {
            x.setAttribute('aria-pressed', 'false');
            x.classList.remove('is-on');
          });
          if (wasOn) {
            current = null;
            out.hidden = true;
            out.textContent = '';
            return;
          }
          current = rg;
          b.setAttribute('aria-pressed', 'true');
          b.classList.add('is-on');
          out.hidden = false;
          if (rg.x != null && rg.y != null) highlightRegionInRow(row, rg.x, rg.y);
          else focusLabelInRow(row, rg.label);
          var ctx = 'Figure region: ' + rg.label + (rg.detail ? '. ' + rg.detail : '') +
            (title ? '. Figure: ' + title : '') +
            (fig.read ? '. How to read: ' + truncate(fig.read, 220) : '');
          explainPartInto(rg.label, ctx, out, null);
        }, { 'aria-pressed': 'false', 'aria-label': 'Ask about region: ' + rg.label });
        chips.appendChild(b);
      });
      panel.appendChild(chips);
      panel.appendChild(out);
    }
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Field-guide plate
   * ------------------------------------------------------------------ */

  var PLATE_POS = [
    [98, 74], [218, 48], [352, 50], [500, 66], [574, 150], [524, 242],
    [402, 270], [236, 262], [104, 226], [314, 112], [432, 154], [176, 156]
  ];

  function mountPlatePanel(row, visual, lesson) {
    var raw = (visual && isObj(visual.plate)) ? visual.plate : null;
    if (!raw) return null;
    var fig = figureFor(lesson);
    var pinsRaw = [];
    if (Array.isArray(raw.pins) && raw.pins.length) pinsRaw = raw.pins;
    else if (fig && Array.isArray(fig.regions) && fig.regions.length) pinsRaw = fig.regions;
    else {
      var cs = activeCardState(row);
      if (cs && cs.items) pinsRaw = cs.items.map(function (it) { return { label: it.label, detail: hotspotDesc(lesson, it.label) }; });
    }
    var pins = normalizeItems(pinsRaw, 12, lesson);
    if (!pins.length) return null;
    pins.forEach(function (p, i) { p.key = 'pin-' + i + '-' + (labelKey(p.label) || i); p.n = i + 1; p.g = null; });
    var title = normSpace(raw.title || (fig && fig.title) || 'Field guide plate');
    var mascot = normSpace(raw.mascot || '');

    var panel = el('section', 'zl-panel zl-plate');
    panel.setAttribute('aria-label', 'Field guide plate: ' + title);
    var badge = el('span', 'zl-count-badge', pins.length + (pins.length === 1 ? ' pin' : ' pins'));
    panel.appendChild(panelHead('Field guide plate', title, badge));
    if (mascot) panel.appendChild(el('p', 'zl-plate-mascot-note', 'Guide: ' + mascot));

    var svg = mkSvg('svg', {
      viewBox: '0 0 640 330', 'class': 'zl-plate-svg', role: 'group',
      'aria-label': 'Field guide plate: ' + title + '. ' + pins.length + ' numbered pins.'
    });
    svg.appendChild(mkSvg('rect', { 'class': 'zl-plate-bg', x: 0, y: 0, width: 640, height: 330, rx: 18 }));
    svg.appendChild(mkSvg('path', { 'class': 'zl-plate-ground', d: 'M0 250 Q 160 230 320 246 T 640 240 L 640 330 L 0 330 Z' }));
    svg.appendChild(mkSvg('ellipse', { 'class': 'zl-plate-shape', cx: 318, cy: 156, rx: 196, ry: 104 }));
    svg.appendChild(mkSvg('ellipse', { 'class': 'zl-plate-shape zl-plate-shape-2', cx: 360, cy: 128, rx: 120, ry: 62 }));
    svg.appendChild(mkSvg('circle', { 'class': 'zl-plate-shape zl-plate-shape-3', cx: 250, cy: 110, r: 26 }));
    svg.appendChild(mkSvg('path', { 'class': 'zl-plate-ridge', d: 'M160 196 Q 320 250 486 190' }));
    svg.appendChild(mkSvg('path', { 'class': 'zl-plate-ridge', d: 'M210 122 Q 322 86 434 132' }));
    var mg = mkSvg('g', { 'class': 'zl-plate-mascot', 'aria-hidden': 'true' });
    mg.appendChild(mkSvg('circle', { 'class': 'zl-mascot-body', cx: 586, cy: 272, r: 22 }));
    mg.appendChild(mkSvg('circle', { 'class': 'zl-mascot-eye', cx: 578, cy: 267, r: 3.2 }));
    mg.appendChild(mkSvg('circle', { 'class': 'zl-mascot-eye', cx: 594, cy: 267, r: 3.2 }));
    mg.appendChild(mkSvg('path', { 'class': 'zl-mascot-smile', d: 'M578 279 Q 586 286 594 279' }));
    svg.appendChild(mg);
    if (mascot) svg.appendChild(mkSvg('text', { 'class': 'zl-plate-mascot-label', x: 586, y: 310, 'text-anchor': 'middle' }, truncate(mascot, 12)));

    pins.forEach(function (p, i) {
      var pos = PLATE_POS[i % PLATE_POS.length];
      var g = mkSvg('g', {
        'class': 'zl-pin zl-plate-pin', tabindex: '0', role: 'button', focusable: 'true',
        'data-zl-idx': String(i), 'aria-label': 'Pin ' + (i + 1) + ': ' + p.label
      });
      var tx = 318 + Math.cos(i * 1.7) * 96;
      var ty = 156 + Math.sin(i * 1.7) * 52;
      g.appendChild(mkSvg('line', { 'class': 'zl-plate-leader', x1: pos[0], y1: pos[1], x2: tx, y2: ty }));
      g.appendChild(mkSvg('circle', { cx: pos[0], cy: pos[1], r: 15, 'class': 'zl-plate-dot' }));
      g.appendChild(mkSvg('text', { x: pos[0], y: pos[1], 'class': 'zl-pin-num', 'text-anchor': 'middle' }, i + 1));
      g.appendChild(mkSvg('text', {
        x: clamp(pos[0], 46, 594), y: pos[1] + 31, 'class': 'zl-plate-pin-label', 'text-anchor': 'middle'
      }, truncate(p.label, 18)));
      svg.appendChild(g);
      p.g = g;
    });

    var readout = el('div', 'zl-plate-readout');
    readout.setAttribute('aria-live', 'polite');
    panel.appendChild(svg);
    panel.appendChild(readout);

    var engine = createQuizEngine(pins.map(function (p) { return { key: p.key, label: p.label }; }));
    var hiddenMode = false;
    var asked = null;
    var hideBtn = null;

    function setActivePin(i) {
      pins.forEach(function (p, j) { if (p.g) p.g.classList.toggle('is-active', j === i); });
    }
    function renderPinLabels() {
      pins.forEach(function (p, i) {
        if (!p.g) return;
        var aria;
        if (hiddenMode) aria = engine.isAnswered(p.key) ? ('Pin ' + (i + 1) + ': ' + p.label) : ('Pin ' + (i + 1) + ': hidden, tap to name it');
        else aria = 'Pin ' + (i + 1) + ': ' + p.label;
        p.g.setAttribute('aria-label', aria);
      });
    }
    function nextPinFor(key) {
      for (var i = 0; i < pins.length; i++) if (pins[i].key === key) return i;
      return -1;
    }
    function renderPlateSummary() {
      if (!hiddenMode) return;
      var stats = engine.stats();
      readout.textContent = '';
      readout.appendChild(el('div', 'zlv-kicker', 'Hide labels self test'));
      readout.appendChild(el('div', 'zl-pop-title', 'You named ' + stats.correct + ' of ' + stats.total + ' pins.'));
      setActivePin(-1);
      if (stats.missed.length) {
        var p = el('p', 'zl-pop-desc');
        p.appendChild(el('strong', null, 'Still to practise: '));
        p.appendChild(document.createTextNode(stats.missed.join(', ')));
        readout.appendChild(p);
      } else if (stats.total > 0) {
        readout.appendChild(el('p', 'zl-pop-desc', 'Every pin named. Try asking Zivo to quiz you on the plate.'));
      }
      var r = el('div', 'zl-row');
      if (stats.missed.length) {
        r.appendChild(mkBtn('Retry missed', 'zlv-btn is-primary zl-quiz-retry', function () {
          setHidden(true, engine.retryKeys());
        }));
      }
      r.appendChild(mkBtn('Show labels', 'zlv-btn zl-pop-close', function () { setHidden(false); }));
      r.appendChild(mkBtn('Ask Zivo to quiz me again', 'zlv-btn', function () {
        zask('Quiz me again on the labelled parts of this plate, one at a time.');
      }));
      readout.appendChild(r);
    }
    function renderPlateAnswered(p, ok, i) {
      readout.textContent = '';
      readout.appendChild(el('div', 'zlv-kicker', 'Hide labels self test'));
      readout.appendChild(el('div', 'zl-pop-title', p.label));
      readout.appendChild(el('p', 'zlv-feedback ' + (ok ? 'is-good' : 'is-bad'), ok ? 'You named this one correctly.' : ('Pin ' + (i + 1) + ' is ' + p.label + '.')));
      if (p.detail) readout.appendChild(el('p', 'zl-pop-desc', p.detail));
      var r = el('div', 'zl-row');
      if (engine.isDone()) {
        r.appendChild(mkBtn('See score', 'zlv-btn is-primary zl-quiz-done', function () { renderPlateSummary(); }));
      } else {
        r.appendChild(mkBtn('Next pin', 'zlv-btn is-primary zl-quiz-next', function () {
          var nk = engine.nextKey();
          var ni = nextPinFor(nk);
          if (ni >= 0) activatePin(ni);
          else renderPlateSummary();
        }));
      }
      r.appendChild(mkBtn('Show labels', 'zlv-btn zl-pop-close', function () { setHidden(false); }));
      readout.appendChild(r);
    }
    function activatePin(i) {
      var p = pins[i];
      if (!p) return;
      setActivePin(i);
      if (!hiddenMode) {
        readout.textContent = '';
        readout.appendChild(el('div', 'zlv-kicker', 'Pin ' + (i + 1)));
        readout.appendChild(el('div', 'zl-pop-title', p.label));
        readout.appendChild(el('p', 'zl-pop-desc', p.detail || 'Ask Zivo about this pin to learn what it shows.'));
        var row1 = el('div', 'zl-row');
        row1.appendChild(mkBtn('Ask Zivo', 'zlv-btn zl-ask-part', function () {
          zask('Explain the part marked pin ' + (i + 1) + ' ("' + p.label + '") on this plate and why it matters.');
        }));
        readout.appendChild(row1);
        return;
      }
      if (engine.isDone()) { renderPlateSummary(); return; }
      if (engine.isAnswered(p.key)) {
        if (p.g) p.g.classList.add('is-revealed');
        renderPlateAnswered(p, engine.wasCorrect(p.key), i);
        return;
      }
      asked = engine.ask(p.key);
      if (!asked) return;
      readout.textContent = '';
      readout.appendChild(el('div', 'zlv-kicker', 'Hide labels self test - ' + (engine.answeredCount() + 1) + ' of ' + engine.total()));
      readout.appendChild(el('div', 'zl-pop-title', 'Which label belongs to pin ' + (i + 1) + '?'));
      var opts = el('div', 'zl-opts');
      var btns = [];
      var fb = el('p', 'zlv-feedback');
      fb.hidden = true;
      var descEl = el('p', 'zl-pop-desc');
      descEl.hidden = true;
      var nextRow = el('div', 'zl-row');
      asked.choices.forEach(function (c, ci) {
        var b = mkBtn(c, 'zlv-opt zl-plate-opt', function () {
          var res = engine.answer(p.key, ci, asked);
          if (!res) return;
          if (p.g) p.g.classList.add('is-revealed');
          btns.forEach(function (x, j) {
            x.disabled = true;
            x.classList.toggle('is-correct', j === asked.correctIdx);
            x.classList.toggle('is-wrong', j === ci && !res.correct);
            x.classList.toggle('is-chosen', j === ci);
          });
          zapi('label_quiz_result', { correct: res.stats.correct, total: res.stats.total, missed: res.stats.missed.slice(0, 12) });
          renderPinLabels();
          fb.hidden = false;
          fb.textContent = res.correct ? 'Correct.' : ('Not quite. Pin ' + (i + 1) + ' is ' + p.label + '.');
          fb.className = 'zlv-feedback ' + (res.correct ? 'is-good' : 'is-bad');
          if (p.detail) { descEl.hidden = false; descEl.textContent = p.detail; }
          nextRow.textContent = '';
          if (res.done) {
            nextRow.appendChild(mkBtn('See score', 'zlv-btn is-primary zl-quiz-done', function () { renderPlateSummary(); }));
          } else {
            nextRow.appendChild(mkBtn('Next pin', 'zlv-btn is-primary zl-quiz-next', function () {
              var nk = engine.nextKey();
              var ni = nextPinFor(nk);
              if (ni >= 0) activatePin(ni);
              else renderPlateSummary();
            }));
          }
          nextRow.appendChild(mkBtn('Show labels', 'zlv-btn zl-pop-close', function () { setHidden(false); }));
        }, { 'aria-label': c });
        btns.push(b);
        opts.appendChild(b);
      });
      readout.appendChild(opts);
      readout.appendChild(fb);
      readout.appendChild(descEl);
      readout.appendChild(nextRow);
    }
    function setHidden(on, retryKeys) {
      hiddenMode = !!on;
      panel.classList.toggle('zl-plate-hidden', hiddenMode);
      if (hideBtn) {
        hideBtn.textContent = hiddenMode ? 'Show labels' : 'Hide labels';
        hideBtn.setAttribute('aria-pressed', hiddenMode ? 'true' : 'false');
      }
      if (hiddenMode) {
        var retry = retryKeys && retryKeys.length ? retryKeys : null;
        engine.start(retry);
        pins.forEach(function (p) {
          if (!p.g) return;
          if (retry && !engine.has(p.key)) p.g.classList.add('is-revealed');
          else p.g.classList.remove('is-revealed');
        });
        renderPinLabels();
        setActivePin(-1);
        readout.textContent = '';
        readout.appendChild(el('div', 'zlv-kicker', 'Hide labels self test'));
        readout.appendChild(el('div', 'zl-pop-title', 'Tap a numbered pin and choose its name.'));
        readout.appendChild(el('p', 'zl-pop-desc', 'Labels are hidden. Each pin asks a quick multiple-choice question.'));
        var r = el('div', 'zl-row');
        r.appendChild(mkBtn('Exit self test', 'zlv-btn zl-pop-close', function () { setHidden(false); }));
        readout.appendChild(r);
        if (retry) {
          var firstIdx = -1;
          pins.forEach(function (p, j) { if (firstIdx < 0 && engine.has(p.key)) firstIdx = j; });
          if (firstIdx >= 0) activatePin(firstIdx);
        }
      } else {
        pins.forEach(function (p) { if (p.g) p.g.classList.remove('is-revealed'); });
        renderPinLabels();
        setActivePin(-1);
        readout.textContent = '';
        readout.appendChild(el('p', 'zl-pop-desc is-muted', 'Tap a numbered pin to see what it names on the plate.'));
      }
    }

    var controls = el('div', 'zl-controls');
    hideBtn = mkBtn('Hide labels', 'zlv-btn zl-plate-hide', function () { setHidden(!hiddenMode); }, { 'aria-pressed': 'false' });
    controls.appendChild(hideBtn);
    panel.appendChild(controls);

    function onSvgAct(e) {
      var g = e.target && e.target.closest ? e.target.closest('.zl-plate-pin') : null;
      if (!g) return;
      if (e.type === 'keydown') {
        if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
        e.preventDefault();
      }
      var idx = parseInt(g.getAttribute('data-zl-idx'), 10);
      if (isFinite(idx)) activatePin(idx);
    }
    svg.addEventListener('click', onSvgAct);
    svg.addEventListener('keydown', onSvgAct);

    setHidden(false);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Scrub-the-mechanism
   * ------------------------------------------------------------------ */

  function mountScrubPanel(row, visual, lesson) {
    var steps = stepsFromVisual(visual);
    var cs = activeCardState(row);
    if (!steps.length) steps = stepsForLesson(lesson, cs);
    if (!steps.length) return null;
    var gate = normalizePredict(visual && visual.predict);
    var panel = el('section', 'zl-panel zl-scrub');
    panel.setAttribute('aria-label', 'Scrub the mechanism');

    var head = panelHead('Scrub the mechanism', 'Follow it step by step');
    var prog = el('span', 'zl-count-badge', 'Step 1 of ' + steps.length);
    head.appendChild(prog);
    panel.appendChild(head);

    var locked = !!gate;
    var index = 0;
    var playing = false;
    var timer = 0;
    var recorded = false;

    var gateBox = null, gateOpts = null;
    if (gate) {
      gateBox = el('div', 'zl-gate');
      gateBox.appendChild(el('div', 'zlv-kicker', 'Predict first'));
      gateBox.appendChild(el('p', 'zl-gate-q', gate.question || 'Before you scrub: what happens next?'));
      gateOpts = el('div', 'zl-opts zl-gate-opts');
      gate.options.forEach(function (opt, i) {
        var b = mkBtn(opt, 'zlv-opt zl-gate-opt', function () {
          if (!locked) return;
          locked = false;
          var correct = gate.answer == null ? null : i === gate.answer;
          qsa('.zl-gate-opt', gateOpts).forEach(function (x, j) {
            x.disabled = true;
            x.classList.toggle('is-chosen', j === i);
            x.classList.toggle('is-correct', gate.answer === j);
            x.classList.toggle('is-wrong', j === i && correct === false);
          });
          var fbText = correct === true ? 'Good call. Now scrub through and check.' :
            (correct === false ? ('Not quite. The model says: ' + gate.options[gate.answer] + '. Scrub to see why.') :
              'Prediction locked. Now scrub to see what happens.');
          var fb = el('p', 'zlv-feedback ' + (correct === true ? 'is-good' : (correct === false ? 'is-bad' : '')), fbText);
          gateBox.appendChild(fb);
          if (gate.why) gateBox.appendChild(el('p', 'zl-why-line', gate.why));
          zapi('visual_answer', { kind: 'predict', answer: i, correct: correct == null ? undefined : correct, detail: 'scrub' });
          syncControls();
        }, { 'aria-label': opt });
        gateOpts.appendChild(b);
      });
      gateBox.appendChild(gateOpts);
      panel.appendChild(gateBox);
    }

    var stepBox = el('div', 'zl-step-box');
    stepBox.setAttribute('aria-live', 'polite');
    var stepLabel = el('div', 'zlv-step-label');
    var stepDetail = el('p', 'zl-step-detail');
    stepBox.appendChild(stepLabel);
    stepBox.appendChild(stepDetail);
    panel.appendChild(stepBox);

    var controls = el('div', 'zl-controls');
    var prevBtn = mkBtn('Back', 'zlv-btn zl-scrub-prev', function () { stopPlay(); go(index - 1); });
    var playBtn = mkBtn('Play', 'zlv-btn is-primary zl-scrub-play', function () { togglePlay(); });
    var nextBtn = mkBtn('Next', 'zlv-btn zl-scrub-next', function () {
      stopPlay();
      if (locked || steps.length < 2) return;
      if (index >= steps.length - 1) { finishScrub(); return; }
      go(index + 1);
    });
    controls.appendChild(prevBtn);
    controls.appendChild(playBtn);
    controls.appendChild(nextBtn);
    panel.appendChild(controls);

    var dots = el('div', 'zl-dots');
    dots.setAttribute('role', 'group');
    dots.setAttribute('aria-label', 'Mechanism steps');
    var dotBtns = steps.map(function (s, i) {
      var d = mkBtn(String(i + 1), 'zl-dot', function () {
        stopPlay();
        if (locked) return;
        go(i);
      }, { 'aria-label': 'Step ' + (i + 1) + (s.label ? ': ' + s.label : '') });
      dots.appendChild(d);
      return d;
    });
    panel.appendChild(dots);

    var doneEl = el('p', 'zlv-feedback is-good');
    doneEl.hidden = true;
    panel.appendChild(doneEl);

    function stepMs() {
      var s = steps[index] || {};
      var words = (String(s.label || '') + ' ' + String(s.detail || '')).split(/\s+/).filter(Boolean).length;
      return clamp(words * 270 + 1700, 2400, 5600);
    }
    function recordScrub() {
      if (recorded) return;
      recorded = true;
      zapi('visual_answer', {
        kind: 'scrub', answer: 'completed', correct: true,
        detail: steps[0] && steps[0].label ? String(steps[0].label).slice(0, 80) : 'scrub'
      });
    }
    function stopPlay() {
      if (!playing) return;
      playing = false;
      if (timer) { clearInterval(timer); timer = 0; }
      renderStep();
    }
    function startPlay() {
      if (locked || steps.length < 2) return;
      playing = true;
      renderStep();
      timer = setInterval(function () {
        if (!playing || locked) { stopPlay(); return; }
        if (index >= steps.length - 1) { stopPlay(); return; }
        go(index + 1, true);
        if (index >= steps.length - 1) stopPlay();
      }, stepMs());
    }
    function togglePlay() {
      if (locked || steps.length < 2) return;
      if (playing) stopPlay(); else startPlay();
    }
    function finishScrub() {
      recordScrub();
      doneEl.hidden = false;
      doneEl.textContent = 'You scrubbed the whole mechanism: ' + (steps[steps.length - 1].label || ('step ' + steps.length)) + '.';
    }
    function renderStep() {
      var s = steps[index] || {};
      stepLabel.textContent = s.label || ('Step ' + (index + 1));
      stepDetail.textContent = s.detail || '';
      stepDetail.hidden = !s.detail;
      prog.textContent = 'Step ' + (index + 1) + ' of ' + steps.length;
      prevBtn.disabled = locked || index <= 0;
      nextBtn.disabled = locked || steps.length < 2;
      playBtn.disabled = locked || steps.length < 2;
      playBtn.textContent = playing ? 'Pause' : 'Play';
      nextBtn.textContent = index >= steps.length - 1 ? 'Finish' : 'Next';
      dotBtns.forEach(function (d, i) {
        d.disabled = locked;
        d.classList.toggle('is-on', i === index);
        if (i === index) d.setAttribute('aria-current', 'step'); else d.removeAttribute('aria-current');
      });
      var card = activeCard(row);
      if (card) {
        var cst = cardStates.get(card);
        if (cst && typeof cst.focusLabel === 'function') cst.focusLabel(s.label || '');
      }
    }
    function go(i, fromPlay) {
      var next = clamp(i, 0, steps.length - 1);
      if (locked) return;
      index = next;
      if (!fromPlay && playing) stopPlay();
      renderStep();
    }
    function syncControls() {
      if (gateOpts) qsa('button', gateOpts).forEach(function (b) { /* locked state managed on click */ });
      renderStep();
    }

    renderStep();
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  What-If slider
   * ------------------------------------------------------------------ */

  function normalizeWhatif(raw) {
    if (!isObj(raw)) return null;
    var min = Number(raw.min), max = Number(raw.max), start = Number(raw.start);
    if (!isFinite(min)) min = 0;
    if (!isFinite(max)) max = 10;
    if (max <= min) max = min + 10;
    if (!isFinite(start)) start = (min + max) / 2;
    start = clamp(start, min, max);
    var outcomes = [];
    if (Array.isArray(raw.outcomes)) {
      raw.outcomes.forEach(function (x) {
        var t = normSpace(typeof x === 'string' ? x : ((isObj(x) && (x.label || x.text || x.name)) || ''));
        if (t && outcomes.length < 5) outcomes.push(t);
      });
    }
    if (!outcomes.length) outcomes = ['Low', 'Middle', 'High'];
    var answer = (typeof raw.answer === 'number' && isFinite(raw.answer) && raw.answer >= 0 && raw.answer < outcomes.length) ? Math.floor(raw.answer) : null;
    return {
      question: normSpace(raw.question || ''),
      variable: normSpace(raw.variable || 'value'),
      unit: raw.unit == null ? '' : String(raw.unit),
      min: min, max: max, start: start, outcomes: outcomes, answer: answer
    };
  }

  function rangeStepFor(min, max, start) {
    if (Number.isInteger(min) && Number.isInteger(max) && Number.isInteger(start) && (max - min) <= 30) return '1';
    return 'any';
  }

  function mountWhatifPanel(row, visual) {
    var w = normalizeWhatif(visual && visual.whatif);
    if (!w) return null;
    var n = w.outcomes.length;
    var panel = el('section', 'zl-panel zl-whatif');
    panel.setAttribute('aria-label', 'What if slider');
    panel.appendChild(panelHead('What if...', w.question || ('Change ' + w.variable), el('span', 'zl-count-badge', w.variable + (w.unit ? ' (' + w.unit + ')' : ''))));

    var gate = n >= 2;
    var locked = gate;
    var predicted = null;
    var correct = null;
    var revealed = false;
    var recordedChoice = false;
    var gateBox = el('div', 'zl-gate');
    gateBox.appendChild(el('div', 'zlv-kicker', 'Predict first'));
    gateBox.appendChild(el('p', 'zl-gate-q', 'What will happen as you change ' + w.variable + '?'));
    var opts = el('div', 'zl-opts zl-gate-opts');
    var optBtns = [];
    w.outcomes.forEach(function (o, i) {
      var b = mkBtn(o, 'zlv-opt zl-whatif-opt', function () {
        if (!locked) return;
        locked = false;
        predicted = i;
        correct = w.answer == null ? null : (i === w.answer);
        optBtns.forEach(function (x, j) {
          x.disabled = true;
          x.classList.toggle('is-chosen', j === i);
        });
        zapi('visual_answer', { kind: 'whatif', answer: i, correct: correct == null ? undefined : correct, detail: w.variable });
        recordedChoice = true;
        gateNote.hidden = false;
        gateNote.textContent = 'Prediction locked: ' + o + '. Drag the slider and watch what changes.';
        body.classList.remove('zl-locked');
        range.disabled = false;
        gateAnswer.hidden = true;
      }, { 'aria-label': o });
      optBtns.push(b);
      opts.appendChild(b);
    });
    gateBox.appendChild(opts);
    var gateNote = el('p', 'zlv-feedback zl-gate-note');
    gateNote.hidden = true;
    var gateAnswer = el('p', 'zlv-feedback zl-gate-answer');
    gateAnswer.hidden = true;
    gateBox.appendChild(gateNote);
    gateBox.appendChild(gateAnswer);
    panel.appendChild(gateBox);

    var body = el('div', 'zl-whatif-body');
    if (locked) body.classList.add('zl-locked');
    var readout = el('div', 'zl-whatif-readout');
    var valEl = el('span', 'zl-readout-val', fmtNum(w.start));
    var unitEl = el('span', 'zl-readout-unit', w.unit);
    var outEl = el('span', 'zl-outcome-chip');
    readout.appendChild(valEl);
    if (w.unit) readout.appendChild(unitEl);
    readout.appendChild(outEl);
    body.appendChild(readout);

    var rangeRow = el('div', 'zl-range-row');
    var rangeId = uid('zl-whatif-range');
    var lab = el('label', 'zl-range-label', w.variable + (w.unit ? ' (' + w.unit + ')' : ''));
    lab.setAttribute('for', rangeId);
    var range = el('input', 'zl-range');
    range.id = rangeId;
    range.type = 'range';
    range.min = String(w.min);
    range.max = String(w.max);
    range.step = rangeStepFor(w.min, w.max, w.start);
    range.value = String(w.start);
    range.disabled = locked;
    range.setAttribute('aria-label', 'Drag the ' + w.variable + ' slider');
    rangeRow.appendChild(lab);
    rangeRow.appendChild(range);
    body.appendChild(rangeRow);

    var svg = mkSvg('svg', { viewBox: '0 0 340 122', 'class': 'zl-trend', 'aria-hidden': 'true' });
    var x0 = 24, x1 = 316, yTop = 36, yBot = 76;
    svg.appendChild(mkSvg('line', { 'class': 'zl-trend-axis', x1: 14, y1: 84, x2: 326, y2: 84 }));
    var pts = [];
    for (var i = 0; i < n; i++) {
      var fx = n > 1 ? i / (n - 1) : 0.5;
      var px = x0 + fx * (x1 - x0);
      var py = yBot - fx * (yBot - yTop);
      pts.push([px, py]);
    }
    svg.appendChild(mkSvg('polyline', {
      'class': 'zl-trend-line',
      points: pts.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ')
    }));
    var nodeEls = [];
    var labelEls = [];
    for (var j = 0; j < n; j++) {
      nodeEls.push(svg.appendChild(mkSvg('circle', { 'class': 'zl-trend-node', cx: pts[j][0], cy: pts[j][1], r: 3.4 })));
      var lx = clamp(pts[j][0], 44, 296);
      labelEls.push(svg.appendChild(mkSvg('text', {
        'class': 'zl-trend-label', x: lx, y: 106, 'text-anchor': 'middle'
      }, truncate(w.outcomes[j], 15))));
    }
    var dot = svg.appendChild(mkSvg('circle', { 'class': 'zl-trend-dot', cx: pts[0][0], cy: pts[0][1], r: 6 }));
    body.appendChild(svg);

    var foot = el('div', 'zl-row zl-whatif-foot');
    var askBtn = mkBtn('Ask what changed', 'zlv-btn', function () {
      if (range.disabled) { ztoast('Lock in a prediction first.'); return; }
      var v = parseFloat(range.value);
      zask('I moved ' + w.variable + ' from ' + fmtNum(w.start) + w.unit + ' to ' + fmtNum(v) + w.unit + ' in this ' + (w.question || 'what-if') + ' model. What changed in the picture, and why?');
    });
    var resetBtn = mkBtn('Reset', 'zlv-btn zl-whatif-reset', function () {
      if (range.disabled) return;
      range.value = String(w.start);
      update(parseFloat(range.value), false);
    });
    foot.appendChild(askBtn);
    foot.appendChild(resetBtn);
    body.appendChild(foot);
    panel.appendChild(body);

    function update(v, fromUser) {
      var frac = clamp((v - w.min) / (w.max - w.min), 0, 1);
      var idx = Math.round(frac * (n - 1));
      valEl.textContent = fmtNum(v);
      outEl.textContent = w.outcomes[idx] || '';
      var cx = x0 + frac * (x1 - x0);
      var cy = yBot - frac * (yBot - yTop);
      dot.setAttribute('cx', cx.toFixed(1));
      dot.setAttribute('cy', cy.toFixed(1));
      labelEls.forEach(function (t, k) { t.classList.toggle('is-nearest', k === idx); });
      nodeEls.forEach(function (c, k) { c.classList.toggle('is-nearest', k === idx); });
      range.setAttribute('aria-valuetext', fmtNum(v) + (w.unit ? ' ' + w.unit : '') + (w.outcomes[idx] ? ', ' + w.outcomes[idx] : ''));
      if (fromUser && !revealed && predicted != null) {
        revealed = true;
        gateAnswer.hidden = false;
        if (correct === true) {
          gateAnswer.className = 'zlv-feedback zl-gate-answer is-good';
          gateAnswer.textContent = 'Your prediction holds: the model shows ' + w.outcomes[w.answer] + '.';
        } else if (correct === false) {
          gateAnswer.className = 'zlv-feedback zl-gate-answer is-bad';
          gateAnswer.textContent = 'Your prediction was ' + w.outcomes[predicted] + '. The model shows ' + w.outcomes[w.answer] + '.';
        } else {
          gateAnswer.className = 'zlv-feedback zl-gate-answer';
          gateAnswer.textContent = 'Compare what moved with your prediction: ' + w.outcomes[predicted] + '.';
        }
      }
      if (fromUser && !recordedChoice && !gate) {
        recordedChoice = true;
        zapi('visual_answer', { kind: 'whatif', answer: idx, detail: w.variable + '=' + fmtNum(v) });
      }
    }
    range.addEventListener('input', function () { update(parseFloat(range.value), true); });
    update(w.start, false);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Mnemonic scene
   * ------------------------------------------------------------------ */

  var MNEM_POS = [
    [50, 56], [108, 104], [166, 52], [224, 102], [282, 54], [338, 106],
    [60, 134], [176, 142], [296, 136], [118, 164], [252, 164]
  ];

  function localCoverage(terms, said) {
    var tokens = textTokens(said);
    var covered = [], missed = [];
    terms.forEach(function (t) {
      var tt = textTokens(t);
      if (!tt.length) { missed.push(t); return; }
      if (tt.length > 1) {
        var hits = 0;
        tt.forEach(function (tok) { if (tokens.indexOf(tok) >= 0) hits++; });
        if (hits / tt.length >= 0.6) covered.push(t); else missed.push(t);
      } else {
        var tok = tt[0];
        var stem = tok.length > 4 ? tok.slice(0, Math.max(4, tok.length - 1)) : tok;
        var ok = tokens.some(function (x) {
          return x === tok || (tok.length >= 4 && x.indexOf(stem) === 0 && Math.abs(x.length - tok.length) <= 3);
        });
        if (ok) covered.push(t); else missed.push(t);
      }
    });
    return {
      score: terms.length ? Math.round(covered.length / terms.length * 100) : 0,
      covered: covered, missed: missed
    };
  }

  function normalizeMnemonic(raw, visual, lesson, row) {
    raw = isObj(raw) ? raw : {};
    var scene = normSpace(raw.scene || raw.title || '');
    var items = normalizeItems(raw.items, 11, lesson);
    if (!items.length) {
      var cs = activeCardState(row);
      if (cs && cs.items && cs.items.length) {
        items = cs.items.slice(0, 11).map(function (it) { return { label: it.label, detail: hotspotDesc(lesson, it.label) }; });
      }
    }
    var jingle = [];
    if (Array.isArray(raw.jingle)) raw.jingle.forEach(function (l) { var t = normSpace(l); if (t && jingle.length < 8) jingle.push(t); });
    if (!scene && !items.length && !jingle.length) return null;
    return { scene: scene, items: items, jingle: jingle };
  }

  function mountMnemonicPanel(row, visual, lesson) {
    var raw = (visual && visual.mnemonic) || (isObj(visual) ? visual : null);
    var data = normalizeMnemonic(raw, visual, lesson, row);
    if (!data) return null;
    var items = data.items;
    var jingle = data.jingle;
    var panel = el('section', 'zl-panel zl-mnemonic');
    panel.setAttribute('aria-label', 'Mnemonic scene');
    panel.appendChild(panelHead('Mnemonic scene', 'Picture this'));
    if (data.scene) panel.appendChild(el('p', 'zl-mnem-scene-text', plain(data.scene)));

    var readout = el('div', 'zl-mnem-readout');
    readout.setAttribute('aria-live', 'polite');
    readout.appendChild(el('p', 'zl-pop-desc is-muted', items.length ? 'Tap a number to see its item.' : 'Read the jingle, then try to say it back.'));

    var pinRefs = [];
    if (items.length) {
      var n = items.length;
      var svg = mkSvg('svg', {
        viewBox: '0 0 380 204', 'class': 'zl-mnem-svg', role: 'group',
        'aria-label': 'Mnemonic scene with ' + n + ' numbered items.'
      });
      svg.appendChild(mkSvg('rect', { 'class': 'zl-scene-bg', x: 1, y: 1, width: 378, height: 202, rx: 14 }));
      var deco = mkSvg('g', { 'aria-hidden': 'true' });
      deco.appendChild(mkSvg('circle', { 'class': 'zl-scene-shape', cx: 64, cy: 150, r: 42 }));
      deco.appendChild(mkSvg('circle', { 'class': 'zl-scene-shape', cx: 306, cy: 46, r: 34 }));
      deco.appendChild(mkSvg('ellipse', { 'class': 'zl-scene-shape', cx: 190, cy: 112, rx: 58, ry: 40 }));
      deco.appendChild(mkSvg('circle', { 'class': 'zl-scene-shape', cx: 338, cy: 170, r: 28 }));
      svg.appendChild(deco);
      var d = '';
      for (var k = 0; k < n; k++) {
        var pp = MNEM_POS[k % MNEM_POS.length];
        d += (k === 0 ? 'M' : 'L') + pp[0] + ' ' + pp[1] + ' ';
      }
      svg.appendChild(mkSvg('path', { 'class': 'zl-scene-path', d: d, 'aria-hidden': 'true' }));
      var pinEls = [], labelEls = [];
      for (var i = 0; i < n; i++) {
        var pos = MNEM_POS[i % MNEM_POS.length];
        var g = mkSvg('g', {
          'class': 'zl-pin zl-mnem-pin', tabindex: '0', role: 'button', focusable: 'true',
          'data-zl-idx': String(i), 'aria-label': 'Item ' + (i + 1) + ': ' + items[i].label
        });
        g.appendChild(mkSvg('circle', { cx: pos[0], cy: pos[1], r: 15, 'class': 'zl-pin-dot' }));
        g.appendChild(mkSvg('text', { x: pos[0], y: pos[1], 'class': 'zl-pin-num', 'text-anchor': 'middle' }, i + 1));
        var lab = mkSvg('text', {
          x: clamp(pos[0], 40, 340), y: pos[1] + 31, 'class': 'zl-pin-label', 'text-anchor': 'middle'
        }, truncate(items[i].label, 17));
        g.appendChild(lab);
        svg.appendChild(g);
        pinEls.push(g);
        labelEls.push(lab);
        pinRefs.push({ pin: g, label: lab });
      }

      var chipBox = el('div', 'zl-row zl-mnem-items');
      var chipRefs = [];
      items.forEach(function (it, ci) {
        var c = mkBtn((ci + 1) + '. ' + it.label, 'zlv-chip zl-mnem-chip', function () { selectItem(ci); }, { 'aria-label': (ci + 1) + '. ' + it.label });
        chipBox.appendChild(c);
        chipRefs.push(c);
      });

      var recall = false;
      function updateMnemLabels() {
        items.forEach(function (it, ci) {
          var revealed = pinRefs[ci].pin.classList.contains('is-revealed');
          var showLabel = !recall || revealed;
          var g = pinRefs[ci].pin;
          g.setAttribute('aria-label', 'Item ' + (ci + 1) + ': ' + (showLabel ? it.label : 'hidden, tap to reveal'));
          if (chipRefs[ci]) {
            chipRefs[ci].textContent = (ci + 1) + '. ' + (showLabel ? it.label : '?');
            chipRefs[ci].setAttribute('aria-label', showLabel ? ((ci + 1) + '. ' + it.label) : ('Reveal item ' + (ci + 1)));
            chipRefs[ci].classList.toggle('is-revealed', recall && revealed);
          }
        });
      }
      function selectItem(ci) {
        var it = items[ci];
        if (!it) return;
        pinRefs.forEach(function (r, j) {
          r.pin.classList.toggle('is-active', j === ci);
          if (chipRefs[j]) chipRefs[j].classList.toggle('is-active', j === ci);
        });
        if (recall) {
          pinRefs[ci].pin.classList.add('is-revealed');
          updateMnemLabels();
        }
        readout.textContent = '';
        readout.appendChild(el('div', 'zlv-kicker', 'Item ' + (ci + 1)));
        readout.appendChild(el('div', 'zl-pop-title', it.label));
        var detail = it.detail || '';
        if (detail) readout.appendChild(el('p', 'zl-pop-desc', detail));
        else readout.appendChild(el('p', 'zl-pop-desc is-muted', 'Link this item to the scene in one sentence of your own.'));
      }
      function onSvgAct(e) {
        var g = e.target && e.target.closest ? e.target.closest('.zl-mnem-pin') : null;
        if (!g) return;
        if (e.type === 'keydown') {
          if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
          e.preventDefault();
        }
        var idx = parseInt(g.getAttribute('data-zl-idx'), 10);
        if (isFinite(idx)) selectItem(idx);
      }
      svg.addEventListener('click', onSvgAct);
      svg.addEventListener('keydown', onSvgAct);
      panel.appendChild(svg);
      panel.appendChild(chipBox);
      panel.appendChild(readout);

      var controls = el('div', 'zl-controls');
      var recallBtn = mkBtn('Recall mode', 'zlv-btn zl-toggle-labels', function () {
        recall = !recall;
        panel.classList.toggle('zlv-recall', recall);
        recallBtn.setAttribute('aria-pressed', recall ? 'true' : 'false');
        recallBtn.textContent = recall ? 'Exit recall mode' : 'Recall mode';
        pinRefs.forEach(function (r, j) {
          if (!recall) { r.pin.classList.remove('is-revealed'); r.pin.classList.remove('is-active'); }
          if (chipRefs[j]) chipRefs[j].classList.remove('is-revealed', 'is-active');
        });
        updateMnemLabels();
        readout.textContent = '';
        readout.appendChild(el('p', 'zl-pop-desc is-muted', recall ? 'Recall mode: labels are hidden. Tap a number to reveal it.' : 'Tap a number to see its item.'));
      }, { 'aria-pressed': 'false' });
      controls.appendChild(recallBtn);
      panel.appendChild(controls);
    } else {
      panel.appendChild(readout);
    }

    if (jingle.length) {
      panel.appendChild(el('div', 'zl-subhead', 'Jingle'));
      var jbox = el('div', 'zl-jingle');
      var jbtns = jingle.map(function (line, i) {
        var b = mkBtn(line, 'zl-jingle-line', function () {
          var was = b.classList.contains('is-on');
          jbtns.forEach(function (x) { x.classList.remove('is-on'); x.setAttribute('aria-pressed', 'false'); });
          if (!was) { b.classList.add('is-on'); b.setAttribute('aria-pressed', 'true'); }
        }, { 'aria-pressed': 'false', 'aria-label': 'Jingle line ' + (i + 1) + ': ' + truncate(line, 60) });
        jbox.appendChild(b);
        return b;
      });
      panel.appendChild(jbox);
    }

    var saveRow = el('div', 'zl-row zl-mnem-save-row');
    var saveBtn = mkBtn('Save to memory', 'zlv-btn zl-save-btn', function () {
      if (saveBtn.disabled) return;
      saveBtn.disabled = true;
      saveBtn.textContent = 'Saving...';
      if (!ZL()) {
        saveBtn.textContent = 'Saved for this session';
        ztoast('Memory saving needs the learning module; kept for this session.');
        return;
      }
      zapi('mnemonic_save', {
        scene: data.scene,
        items: items.map(function (it) { return { label: it.label, detail: it.detail || '' }; })
      }).then(function (res) {
        if (res && res.ok === false) {
          saveBtn.disabled = false;
          saveBtn.textContent = 'Save to memory';
          ztoast('Could not save this mnemonic right now.');
        } else {
          saveBtn.textContent = 'Saved';
          ztoast('Saved to your memory list.');
        }
      });
    });
    saveRow.appendChild(saveBtn);
    panel.appendChild(saveRow);

    var singBox = el('div', 'zl-sing');
    singBox.appendChild(el('div', 'zl-subhead', 'Sing it back'));
    var ta = el('textarea', 'zl-sing-input');
    ta.rows = 2;
    ta.placeholder = 'Type or say the scene or jingle back in your own words...';
    ta.setAttribute('aria-label', 'Your sing-back attempt');
    singBox.appendChild(ta);
    var singRow = el('div', 'zl-row');
    var mic = null;
    var micBtn = null;
    if (window.SpeechRecognition || window.webkitSpeechRecognition) {
      micBtn = mkBtn('Say it', 'zlv-btn zl-sing-mic', function () {
        if (mic) {
          try { mic.stop(); } catch (e) {}
          mic = null;
          micBtn.textContent = 'Say it';
          micBtn.setAttribute('aria-pressed', 'false');
          return;
        }
        ta.value = '';
        mic = makeSpeechOnce(function (txt) { ta.value = txt; }, function (state) {
          if (state === 'end' || state === 'error') {
            mic = null;
            micBtn.textContent = 'Say it';
            micBtn.setAttribute('aria-pressed', 'false');
            if (state === 'error') ztoast('Microphone not available. Type your answer instead.');
          }
        });
        if (mic) {
          micBtn.textContent = 'Stop';
          micBtn.setAttribute('aria-pressed', 'true');
        } else {
          ztoast('Microphone not available. Type your answer instead.');
          ta.focus();
        }
      }, { 'aria-pressed': 'false' });
      singRow.appendChild(micBtn);
    }
    var checkBtn = mkBtn('Check my recall', 'zlv-btn is-primary zl-sing-check', function () {
      var said = normSpace(ta.value);
      if (!said) { ztoast('Say or type your version first.'); ta.focus(); return; }
      var terms = items.map(function (it) { return it.label; });
      if (!terms.length) terms = jingle.slice(0);
      if (!terms.length) { ztoast('Nothing to check yet.'); return; }
      var local = localCoverage(terms, said);
      checkBtn.disabled = true;
      zapi('mnemonic_check', { terms: terms, said: said }).then(function (res) {
        checkBtn.disabled = false;
        var hasServer = res && (typeof res.score === 'number' || Array.isArray(res.covered) || Array.isArray(res.missed));
        var score = (res && typeof res.score === 'number' && isFinite(res.score)) ? clamp(Math.round(res.score), 0, 100) : local.score;
        var covered = (res && Array.isArray(res.covered) && res.covered.length) ? res.covered : local.covered;
        var missed = (res && Array.isArray(res.missed) && res.missed.length) ? res.missed : local.missed;
        if (!hasServer) { covered = local.covered; missed = local.missed; score = local.score; }
        var result = qs('.zl-sing-result', singBox);
        if (!result) { result = el('div', 'zl-sing-result'); result.setAttribute('aria-live', 'polite'); singBox.appendChild(result); }
        result.textContent = '';
        result.appendChild(el('div', 'zl-sing-score', 'Recall score: ' + score + '%'));
        var bar = el('div', 'zlv-bar');
        var fill = el('div', 'zlv-bar-fill');
        fill.style.width = score + '%';
        bar.appendChild(fill);
        result.appendChild(bar);
        if (covered.length) {
          var cRow = el('div', 'zl-row zl-sing-chips');
          covered.forEach(function (t) { cRow.appendChild(el('span', 'zl-mini-chip is-good', t)); });
          result.appendChild(cRow);
        }
        if (missed.length) {
          var mRow = el('div', 'zl-row zl-sing-chips');
          mRow.appendChild(el('span', 'zl-mini-label', 'Still missing:'));
          missed.forEach(function (t) { mRow.appendChild(el('span', 'zl-mini-chip is-bad', t)); });
          result.appendChild(mRow);
        }
      });
    });
    singRow.appendChild(checkBtn);
    singBox.appendChild(singRow);
    panel.appendChild(singBox);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Build-to-Learn mini labs
   * ------------------------------------------------------------------ */

  function normalizeLabOutcomes(raw) {
    var out = [];
    if (Array.isArray(raw)) raw.forEach(function (x) {
      var t = normSpace(typeof x === 'string' ? x : ((isObj(x) && (x.label || x.text || x.name)) || ''));
      if (t && out.length < 5) out.push(t);
    });
    return out;
  }

  function labNum(v, fallback) {
    var n = Number(v);
    return (isFinite(n) ? n : fallback);
  }

  function buildScaleSvg(labels) {
    var svg = mkSvg('svg', { viewBox: '0 0 320 88', 'class': 'zl-trend zl-lab-scale', 'aria-hidden': 'true' });
    var n = labels.length;
    var x0 = 24, x1 = 296, y = 36;
    svg.appendChild(mkSvg('line', { 'class': 'zl-trend-axis', x1: 10, y1: y, x2: 310, y2: y }));
    var pts = [];
    var labelEls = [], nodeEls = [];
    for (var i = 0; i < n; i++) {
      var fx = n > 1 ? i / (n - 1) : 0.5;
      var px = x0 + fx * (x1 - x0);
      pts.push(px);
      nodeEls.push(svg.appendChild(mkSvg('circle', { 'class': 'zl-trend-node', cx: px, cy: y, r: 3.4 })));
      labelEls.push(svg.appendChild(mkSvg('text', {
        'class': 'zl-trend-label', x: clamp(px, 44, 280), y: 72, 'text-anchor': 'middle'
      }, truncate(labels[i], 12))));
    }
    var marker = svg.appendChild(mkSvg('circle', { 'class': 'zl-trend-dot', cx: pts[0], cy: y, r: 7 }));
    return { svg: svg, marker: marker, labelEls: labelEls, nodeEls: nodeEls, x0: x0, x1: x1, y: y };
  }

  function buildSliderLab(lab, root, state, recordLab) {
    var outcomes = normalizeLabOutcomes(lab.items);
    if (outcomes.length < 2) outcomes = ['Low', 'Middle', 'High'];
    var min = labNum(lab.min, 0), max = labNum(lab.max, 10);
    if (max <= min) max = min + 10;
    var start = clamp(labNum(lab.start, (min + max) / 2), min, max);
    var unit = lab.unit || '';
    var varName = lab.variable || 'value';
    var scale = buildScaleSvg(outcomes);
    var n = outcomes.length;
    var readout = el('div', 'zl-lab-readout');
    var valEl = el('span', 'zl-readout-val', fmtNum(start));
    var unitEl = el('span', 'zl-readout-unit', unit);
    var chip = el('span', 'zl-outcome-chip');
    readout.appendChild(valEl);
    if (unit) readout.appendChild(unitEl);
    readout.appendChild(chip);
    var range = el('input', 'zl-range');
    range.type = 'range';
    range.min = String(min);
    range.max = String(max);
    range.step = rangeStepFor(min, max, start);
    range.value = String(start);
    range.setAttribute('aria-label', 'Drag the ' + varName + ' slider');
    var labEl = el('label', 'zl-range-label', varName + (unit ? ' (' + unit + ')' : ''));
    root.appendChild(readout);
    root.appendChild(labEl);
    root.appendChild(range);
    root.appendChild(scale.svg);
    var current = start, outcomeNow = outcomes[0];
    function update(v) {
      current = v;
      var frac = clamp((v - min) / (max - min), 0, 1);
      var idx = Math.round(frac * (n - 1));
      outcomeNow = outcomes[idx] || '';
      valEl.textContent = fmtNum(v);
      chip.textContent = outcomeNow;
      scale.marker.setAttribute('cx', (scale.x0 + frac * (scale.x1 - scale.x0)).toFixed(1));
      scale.labelEls.forEach(function (t, k) { t.classList.toggle('is-nearest', k === idx); });
      scale.nodeEls.forEach(function (c, k) { c.classList.toggle('is-nearest', k === idx); });
      range.setAttribute('aria-valuetext', fmtNum(v) + (unit ? ' ' + unit : '') + (outcomeNow ? ', ' + outcomeNow : ''));
    }
    function summary() { return varName + ' is ' + fmtNum(current) + unit + ' (' + outcomeNow + ')'; }
    range.addEventListener('input', function () { update(parseFloat(range.value)); });
    range.addEventListener('change', function () {
      if (state.locked) return;
      update(parseFloat(range.value));
      recordLab(summary(), 'value=' + fmtNum(current) + unit);
    });
    update(start);
    return {
      setEnabled: function (on) { range.disabled = !on; },
      summary: summary
    };
  }

  function buildOrderLab(lab, root, state, recordLab) {
    var items = [];
    if (Array.isArray(lab.items)) lab.items.forEach(function (x) {
      var t = normSpace(typeof x === 'string' ? x : ((isObj(x) && (x.label || x.text || x.name)) || ''));
      if (t && items.length < 10) items.push(t);
    });
    if (items.length < 2) return null;
    var n = items.length;
    var order = items.map(function (_, i) { return i; });
    var bank = shuffle(order);
    if (n > 1 && bank.join(',') === order.join(',')) bank.push(bank.shift());
    var chosen = [];
    root.appendChild(el('p', 'zl-pop-desc is-muted', 'Tap the items in the right order. Tap a placed item to send it back.'));
    var slotsEl = el('div', 'zl-order-slots');
    root.appendChild(slotsEl);
    var bankEl = el('div', 'zl-row zl-order-bank');
    root.appendChild(bankEl);
    var ctrls = el('div', 'zl-row');
    var checkBtn = mkBtn('Check order', 'zlv-btn is-primary zl-order-check', check);
    var resetBtn = mkBtn('Reset', 'zlv-btn zl-order-reset', function () {
      if (state.locked) return;
      chosen = [];
      render();
    });
    var revealBtn = mkBtn('Show correct order', 'zlv-btn zl-order-reveal', function () {
      if (state.locked) return;
      chosen = order.slice();
      bank = [];
      render();
    });
    var revealRow = el('div', 'zl-row zl-order-reveal-row');
    revealRow.hidden = true;
    revealRow.appendChild(revealBtn);
    ctrls.appendChild(checkBtn);
    ctrls.appendChild(resetBtn);
    root.appendChild(ctrls);
    root.appendChild(revealRow);
    var fb = el('p', 'zlv-feedback');
    fb.hidden = true;
    root.appendChild(fb);

    function render() {
      slotsEl.textContent = '';
      if (!chosen.length) slotsEl.appendChild(el('div', 'zl-order-empty', 'Your order appears here.'));
      chosen.forEach(function (origIdx, pos) {
        var b = mkBtn((pos + 1) + '. ' + items[origIdx], 'zlv-chip zl-order-slot', function () {
          if (state.locked) return;
          chosen.splice(pos, 1);
          render();
        }, { 'aria-label': 'Send back to bank: ' + items[origIdx] });
        slotsEl.appendChild(b);
      });
      bankEl.textContent = '';
      var used = {};
      chosen.forEach(function (i) { used[i] = true; });
      bank.forEach(function (origIdx) {
        if (used[origIdx]) return;
        bankEl.appendChild(mkBtn(items[origIdx], 'zlv-chip zl-order-chip', function () {
          if (state.locked) return;
          chosen.push(origIdx);
          render();
        }, { 'aria-label': 'Place next: ' + items[origIdx] }));
      });
      if (!bankEl.children.length) bankEl.appendChild(el('span', 'zl-mini-label', 'All items placed.'));
      checkBtn.disabled = chosen.length !== n;
      resetBtn.disabled = !chosen.length;
      revealRow.hidden = true;
      fb.hidden = true;
    }
    function check() {
      if (state.locked || chosen.length !== n) return;
      var got = chosen.map(function (i) { return items[i]; });
      var matches = 0;
      got.forEach(function (g, i) { if (g === order[i] || got[i] === items[i]) matches++; });
      var all = matches === n;
      fb.hidden = false;
      fb.className = 'zlv-feedback ' + (all ? 'is-good' : 'is-bad');
      fb.textContent = all ? 'Correct order.' : (matches + ' of ' + n + ' in the right place. Tap a placed item to move it, then check again.');
      revealRow.hidden = all;
      recordLab('order: ' + got.join(' > '), 'order', all);
    }
    render();
    return {
      setEnabled: function (on) { if (!on) { checkBtn.disabled = true; resetBtn.disabled = true; } else { render(); } },
      summary: function () {
        return chosen.length ? ('my order: ' + chosen.map(function (i) { return items[i]; }).join(' > ')) : ('items in the lab: ' + items.join(', '));
      }
    };
  }

  function makeBarRow(label) {
    var wrap = el('div', 'zl-bar-row');
    var lab = el('span', 'zlv-bar-label', label);
    var track = el('div', 'zl-bar-track');
    var fill = el('div', 'zlv-bar-fill');
    track.appendChild(fill);
    wrap.appendChild(lab);
    wrap.appendChild(track);
    return { wrap: wrap, label: lab, fill: fill };
  }

  function buildLeverLab(lab, root, state, recordLab) {
    var min = labNum(lab.min, 1), max = labNum(lab.max, 10);
    if (max <= min) max = min + 4;
    var start = clamp(labNum(lab.start, 4), min, max);
    var unit = lab.unit || 'm';
    var varName = lab.variable || 'effort arm';
    var loadTorque = 20, effortForce = 10;
    var svg = mkSvg('svg', { viewBox: '0 0 320 132', 'class': 'zl-lab-svg zl-lever-svg', 'aria-hidden': 'true' });
    svg.appendChild(mkSvg('polygon', { 'class': 'zl-lab-stand', points: '160,116 142,116 151,92 169,92' }));
    var beam = svg.appendChild(mkSvg('line', { 'class': 'zl-lever-beam', x1: 76, y1: 88, x2: 244, y2: 88 }));
    var wLeft = svg.appendChild(mkSvg('rect', { 'class': 'zl-lab-weight', x: 70, y: 82, width: 16, height: 16, rx: 3 }));
    var wRight = svg.appendChild(mkSvg('rect', { 'class': 'zl-lab-weight zl-lab-weight-load', x: 236, y: 82, width: 16, height: 16, rx: 3 }));
    svg.appendChild(mkSvg('text', { 'class': 'zl-trend-label', x: 26, y: 124, 'text-anchor': 'start' }, 'Effort'));
    svg.appendChild(mkSvg('text', { 'class': 'zl-trend-label', x: 294, y: 124, 'text-anchor': 'end' }, 'Load'));
    svg.appendChild(mkSvg('circle', { 'class': 'zl-trend-node', cx: 160, cy: 88, r: 4 }));

    var readout = el('div', 'zl-lab-readout');
    var chip = el('span', 'zl-outcome-chip');
    readout.appendChild(chip);
    var bars = el('div', 'zl-bars');
    var rowEff = makeBarRow('Effort torque');
    var rowLoad = makeBarRow('Load torque');
    bars.appendChild(rowEff.wrap);
    bars.appendChild(rowLoad.wrap);
    var formula = el('p', 'zl-pop-desc is-muted', '');
    var range = el('input', 'zl-range');
    range.type = 'range';
    range.min = String(min);
    range.max = String(max);
    range.step = rangeStepFor(min, max, start);
    range.value = String(start);
    range.setAttribute('aria-label', 'Drag the ' + varName + ' slider');
    root.appendChild(readout);
    root.appendChild(svg);
    root.appendChild(bars);
    root.appendChild(formula);
    root.appendChild(el('label', 'zl-range-label', varName + (unit ? ' (' + unit + ')' : '')));
    root.appendChild(range);
    var current = start, outcomeNow = '';
    function update(d) {
      current = d;
      var effortTorque = effortForce * d;
      var diff = effortTorque - loadTorque;
      var deg = -clamp(diff * 0.8, -13, 13);
      var a = deg * Math.PI / 180;
      function rx(dx, dy) { return 160 + dx * Math.cos(a) - dy * Math.sin(a); }
      function ry(dx, dy) { return 88 + dx * Math.sin(a) + dy * Math.cos(a); }
      var lx = rx(-84, 0), ly = ry(-84, 0), rrx = rx(84, 0), rry = ry(84, 0);
      beam.setAttribute('x1', lx.toFixed(1));
      beam.setAttribute('y1', ly.toFixed(1));
      beam.setAttribute('x2', rrx.toFixed(1));
      beam.setAttribute('y2', rry.toFixed(1));
      wLeft.setAttribute('x', (lx - 8).toFixed(1));
      wLeft.setAttribute('y', (ly - 8).toFixed(1));
      wRight.setAttribute('x', (rrx - 8).toFixed(1));
      wRight.setAttribute('y', (rry - 8).toFixed(1));
      var top = Math.max(effortTorque, loadTorque, 1);
      rowEff.fill.style.width = clamp(effortTorque / top * 100, 2, 100).toFixed(0) + '%';
      rowLoad.fill.style.width = clamp(loadTorque / top * 100, 2, 100).toFixed(0) + '%';
      rowEff.label.textContent = 'Effort torque = ' + effortForce + ' N x ' + fmtNum(d) + unit + ' = ' + fmtNum(effortTorque) + ' N m';
      rowLoad.label.textContent = 'Load torque = ' + fmtNum(loadTorque) + ' N m';
      formula.textContent = 'Balance happens when effort torque equals load torque.';
      if (Math.abs(diff) < 0.01) outcomeNow = 'Balanced: the beam stays level.';
      else if (diff > 0) outcomeNow = 'Effort torque is larger: the load lifts.';
      else outcomeNow = 'Load torque is larger: the load stays down.';
      chip.textContent = outcomeNow;
      range.setAttribute('aria-valuetext', fmtNum(d) + unit + ', ' + outcomeNow);
    }
    function summary() { return outcomeNow + ' with ' + varName + ' ' + fmtNum(current) + unit; }
    range.addEventListener('input', function () { update(parseFloat(range.value)); });
    range.addEventListener('change', function () {
      if (state.locked) return;
      update(parseFloat(range.value));
      recordLab(summary(), 'arm=' + fmtNum(current) + unit);
    });
    update(start);
    return {
      setEnabled: function (on) { range.disabled = !on; },
      summary: summary
    };
  }

  function buildRampLab(lab, root, state, recordLab) {
    var min = labNum(lab.min, 5), max = labNum(lab.max, 60);
    if (min < 1) min = 1;
    if (max > 80) max = 80;
    if (max <= min) max = Math.min(80, min + 40);
    var start = clamp(labNum(lab.start, 25), min, max);
    var unit = lab.unit || 'deg';
    var varName = lab.variable || 'ramp angle';
    var weight = 100;
    var svg = mkSvg('svg', { viewBox: '0 0 330 152', 'class': 'zl-lab-svg zl-ramp-svg', 'aria-hidden': 'true' });
    svg.appendChild(mkSvg('line', { 'class': 'zl-trend-axis', x1: 30, y1: 130, x2: 316, y2: 130 }));
    var vLine = svg.appendChild(mkSvg('line', { 'class': 'zl-lab-dash', x1: 180, y1: 130, x2: 180, y2: 40 }));
    var slope = svg.appendChild(mkSvg('line', { 'class': 'zl-lab-slope', x1: 70, y1: 130, x2: 180, y2: 60 }));
    var arc = svg.appendChild(mkSvg('path', { 'class': 'zl-lab-arc', d: '' }));
    var thetaText = svg.appendChild(mkSvg('text', { 'class': 'zl-trend-label', x: 120, y: 122, 'text-anchor': 'middle' }, ''));
    var block = svg.appendChild(mkSvg('rect', { 'class': 'zl-lab-block', x: 130, y: 70, width: 24, height: 17, rx: 3 }));
    var arrow = svg.appendChild(mkSvg('line', { 'class': 'zl-lab-arrow', x1: 150, y1: 90, x2: 150, y2: 116 }));
    var arrowHead = svg.appendChild(mkSvg('polygon', { 'class': 'zl-lab-arrow', points: '150,122 145,112 155,112' }));
    var wLabel = svg.appendChild(mkSvg('text', { 'class': 'zl-trend-label', x: 158, y: 110, 'text-anchor': 'start' }, 'W'));
    var readout = el('div', 'zl-lab-readout');
    var valEl = el('span', 'zl-readout-val', '');
    var unitEl = el('span', 'zl-readout-unit', 'N');
    var chip = el('span', 'zl-outcome-chip');
    readout.appendChild(valEl);
    readout.appendChild(unitEl);
    readout.appendChild(chip);
    var bars = el('div', 'zl-bars');
    var rowPar = makeBarRow('Down the ramp');
    var rowPerp = makeBarRow('Into the ramp');
    bars.appendChild(rowPar.wrap);
    bars.appendChild(rowPerp.wrap);
    var range = el('input', 'zl-range');
    range.type = 'range';
    range.min = String(min);
    range.max = String(max);
    range.step = rangeStepFor(min, max, start);
    range.value = String(start);
    range.setAttribute('aria-label', 'Drag the ' + varName + ' slider');
    root.appendChild(readout);
    root.appendChild(svg);
    root.appendChild(bars);
    root.appendChild(el('label', 'zl-range-label', varName + (unit ? ' (' + unit + ')' : '')));
    root.appendChild(range);
    var current = start, parNow = 0, perpNow = 0;
    function update(deg) {
      current = deg;
      var rad = deg * Math.PI / 180;
      var px = 70, py = 130, L = 112;
      var ex = px + L * Math.cos(rad), ey = py - L * Math.sin(rad);
      slope.setAttribute('x2', ex.toFixed(1));
      slope.setAttribute('y2', ey.toFixed(1));
      vLine.setAttribute('x2', ex.toFixed(1));
      vLine.setAttribute('y2', ey.toFixed(1));
      var r = 26;
      var ax = px + r, ay = py;
      var bx = px + r * Math.cos(rad), by = py - r * Math.sin(rad);
      arc.setAttribute('d', 'M ' + ax + ' ' + ay + ' A ' + r + ' ' + r + ' 0 0 0 ' + bx.toFixed(1) + ' ' + by.toFixed(1));
      thetaText.setAttribute('x', (px + (r + 18) * Math.cos(rad / 2)).toFixed(1));
      thetaText.setAttribute('y', (py - (r + 18) * Math.sin(rad / 2) + 4).toFixed(1));
      thetaText.textContent = fmtNum(deg) + ' ' + unit;
      var t = 0.68;
      var kx = px + L * t * Math.cos(rad), ky = py - L * t * Math.sin(rad);
      block.setAttribute('x', (kx - 12).toFixed(1));
      block.setAttribute('y', (ky - 8).toFixed(1));
      block.setAttribute('transform', 'rotate(' + (-deg).toFixed(1) + ' ' + kx.toFixed(1) + ' ' + ky.toFixed(1) + ')');
      arrow.setAttribute('x1', kx.toFixed(1));
      arrow.setAttribute('y1', (ky + 10).toFixed(1));
      arrow.setAttribute('x2', kx.toFixed(1));
      arrow.setAttribute('y2', (ky + 34).toFixed(1));
      arrowHead.setAttribute('points', [kx, ky + 40, kx - 5, ky + 30, kx + 5, ky + 30].map(function (n) { return n.toFixed(1); }).join(' '));
      wLabel.setAttribute('x', (kx + 8).toFixed(1));
      wLabel.setAttribute('y', (ky + 30).toFixed(1));
      parNow = weight * Math.sin(rad);
      perpNow = weight * Math.cos(rad);
      valEl.textContent = fmtNum(parNow);
      chip.textContent = 'N down the ramp';
      rowPar.label.textContent = 'Down the ramp: ' + fmtNum(parNow) + ' N';
      rowPerp.label.textContent = 'Into the ramp: ' + fmtNum(perpNow) + ' N';
      rowPar.fill.style.width = clamp(parNow / weight * 100, 2, 100).toFixed(0) + '%';
      rowPerp.fill.style.width = clamp(perpNow / weight * 100, 2, 100).toFixed(0) + '%';
      range.setAttribute('aria-valuetext', fmtNum(deg) + ' ' + unit + ', ' + fmtNum(parNow) + ' N down the ramp');
    }
    function summary() { return varName + ' ' + fmtNum(current) + ' ' + unit + ': ' + fmtNum(parNow) + ' N down the ramp and ' + fmtNum(perpNow) + ' N into it'; }
    range.addEventListener('input', function () { update(parseFloat(range.value)); });
    range.addEventListener('change', function () {
      if (state.locked) return;
      update(parseFloat(range.value));
      recordLab(summary(), 'angle=' + fmtNum(current) + unit);
    });
    update(start);
    return {
      setEnabled: function (on) { range.disabled = !on; },
      summary: summary
    };
  }

  function buildCircuitLab(lab, root, state, recordLab) {
    var vMin = labNum(lab.min, 1), vMax = labNum(lab.max, 12);
    if (vMax <= vMin) vMax = vMin + 6;
    var vStart = clamp(labNum(lab.start, 6), vMin, vMax);
    var rMin = 1, rMax = 20, rStart = 3;
    var svg = mkSvg('svg', { viewBox: '0 0 340 148', 'class': 'zl-lab-svg zl-circuit-svg', 'aria-hidden': 'true' });
    svg.appendChild(mkSvg('path', {
      'class': 'zl-lab-wire',
      d: 'M80 34 H150 L156 24 L164 44 L172 24 L180 44 L188 24 L194 34 H200 H280 V108 H80 V88 M80 62 V34'
    }));
    var flow = svg.appendChild(mkSvg('path', {
      'class': 'zl-flow',
      d: 'M80 34 H150 L156 24 L164 44 L172 24 L180 44 L188 24 L194 34 H200 H280 V108 H80 V88'
    }));
    svg.appendChild(mkSvg('line', { 'class': 'zl-lab-wire zl-lab-plate', x1: 62, y1: 62, x2: 98, y2: 62 }));
    svg.appendChild(mkSvg('line', { 'class': 'zl-lab-wire zl-lab-plate', x1: 72, y1: 88, x2: 88, y2: 88 }));
    var vText = svg.appendChild(mkSvg('text', { 'class': 'zl-lab-svg-label', x: 54, y: 72, 'text-anchor': 'end' }, ''));
    var rText = svg.appendChild(mkSvg('text', { 'class': 'zl-lab-svg-label', x: 175, y: 16, 'text-anchor': 'middle' }, ''));
    var iText = svg.appendChild(mkSvg('text', { 'class': 'zl-lab-svg-label zl-lab-i-label', x: 176, y: 128, 'text-anchor': 'middle' }, ''));
    var readout = el('div', 'zl-lab-readout');
    var valEl = el('span', 'zl-readout-val', '2.00');
    var unitEl = el('span', 'zl-readout-unit', 'A');
    var chip = el('span', 'zl-outcome-chip', 'current');
    readout.appendChild(valEl);
    readout.appendChild(unitEl);
    readout.appendChild(chip);
    var formula = el('p', 'zl-pop-desc is-muted', '');
    var vRow = el('div', 'zl-range-row');
    var vLab = el('label', 'zl-range-label', 'Voltage V (' + (lab.unit || 'V') + ')');
    var vRange = el('input', 'zl-range');
    vRange.type = 'range';
    vRange.min = String(vMin);
    vRange.max = String(vMax);
    vRange.step = rangeStepFor(vMin, vMax, vStart);
    vRange.value = String(vStart);
    vRange.setAttribute('aria-label', 'Drag the voltage slider');
    vRow.appendChild(vLab);
    vRow.appendChild(vRange);
    var rRow = el('div', 'zl-range-row');
    var rLab = el('label', 'zl-range-label', 'Resistance R (ohm)');
    var rRange = el('input', 'zl-range');
    rRange.type = 'range';
    rRange.min = String(rMin);
    rRange.max = String(rMax);
    rRange.step = '1';
    rRange.value = String(rStart);
    rRange.setAttribute('aria-label', 'Drag the resistance slider');
    rRow.appendChild(rLab);
    rRow.appendChild(rRange);
    root.appendChild(readout);
    root.appendChild(svg);
    root.appendChild(formula);
    root.appendChild(vRow);
    root.appendChild(rRow);
    var curV = vStart, curR = rStart;
    function update() {
      var v = parseFloat(vRange.value);
      var r = parseFloat(rRange.value);
      curV = v; curR = r;
      var i = v / r;
      vText.textContent = fmtNum(v) + ' ' + (lab.unit || 'V');
      rText.textContent = fmtNum(r) + ' ohm';
      iText.textContent = 'I = ' + i.toFixed(2) + ' A';
      valEl.textContent = i.toFixed(2);
      formula.textContent = 'I = V / R = ' + fmtNum(v) + ' V / ' + fmtNum(r) + ' ohm = ' + i.toFixed(2) + ' A';
      flow.style.animationDuration = clamp(3 / Math.max(i, 0.05), 0.25, 3).toFixed(2) + 's';
      vRange.setAttribute('aria-valuetext', fmtNum(v) + ' ' + (lab.unit || 'V') + ', current ' + i.toFixed(2) + ' A');
      rRange.setAttribute('aria-valuetext', fmtNum(r) + ' ohm, current ' + i.toFixed(2) + ' A');
    }
    function summary() {
      var i = curV / curR;
      return 'voltage ' + fmtNum(curV) + ' V and resistance ' + fmtNum(curR) + ' ohm gives current ' + i.toFixed(2) + ' A';
    }
    function commit() {
      if (state.locked) return;
      update();
      recordLab(summary(), 'V=' + fmtNum(curV) + ',R=' + fmtNum(curR));
    }
    vRange.addEventListener('input', update);
    rRange.addEventListener('input', update);
    vRange.addEventListener('change', commit);
    rRange.addEventListener('change', commit);
    update();
    return {
      setEnabled: function (on) { vRange.disabled = !on; rRange.disabled = !on; },
      summary: summary
    };
  }

  function mountLabPanel(row, visual, lesson) {
    var raw = (visual && visual.lab) || (lesson && lesson.lab) || null;
    if (!isObj(raw)) return null;
    var kind = String(raw.kind || '').toLowerCase();
    if (['slider', 'order', 'lever', 'ramp', 'circuit'].indexOf(kind) < 0) kind = 'slider';
    var lab = {
      kind: kind,
      question: normSpace(raw.question || ''),
      variable: normSpace(raw.variable || ''),
      unit: raw.unit == null ? '' : String(raw.unit),
      min: raw.min, max: raw.max, start: raw.start,
      items: raw.items
    };
    var predict = [];
    if (Array.isArray(raw.predict)) raw.predict.forEach(function (o) {
      var t = normSpace(typeof o === 'string' ? o : ((isObj(o) && (o.label || o.text)) || ''));
      if (t && predict.length < 4) predict.push(t);
    });
    var predictAns = (typeof raw.answer === 'number' && isFinite(raw.answer) && raw.answer >= 0 && raw.answer < predict.length) ? Math.floor(raw.answer) : null;
    var gate = predict.length >= 2;
    var state = { locked: gate };
    var lastRecordKey = '';
    var kindLabels = { slider: 'Slider lab', order: 'Order lab', lever: 'Lever lab', ramp: 'Ramp lab', circuit: 'Circuit lab' };

    var panel = el('section', 'zl-panel zl-lab');
    panel.setAttribute('aria-label', kindLabels[kind]);
    panel.appendChild(panelHead('Mini lab', lab.question || ('Try the ' + kind + ' lab'), el('span', 'zl-count-badge', kindLabels[kind])));

    var gateBox = null, gateOpts = null, gateFb = null;
    if (gate) {
      gateBox = el('div', 'zl-gate');
      gateBox.appendChild(el('div', 'zlv-kicker', 'Predict first'));
      gateBox.appendChild(el('p', 'zl-gate-q', lab.question || ('What will happen in this ' + kind + ' lab?')));
      gateOpts = el('div', 'zl-opts zl-gate-opts');
      gateFb = el('p', 'zlv-feedback zl-gate-note');
      gateFb.hidden = true;
      panel.appendChild(gateBox);
    }

    var body = el('div', 'zl-lab-body');
    if (state.locked) body.classList.add('zl-locked');
    var ctlRoot = el('div', 'zl-lab-ctl');
    body.appendChild(ctlRoot);
    panel.appendChild(body);

    function recordLab(readoutText, detail, correct) {
      var key = String(readoutText || '') + '|' + String(detail || '') + '|' + String(correct);
      if (key === lastRecordKey) return;
      lastRecordKey = key;
      var payload = {
        kind: 'lab',
        answer: String(readoutText || '').slice(0, 200),
        detail: (kind + (lab.question ? ': ' + lab.question : '') + ' | ' + String(detail || '')).slice(0, 300)
      };
      if (typeof correct === 'boolean') payload.correct = correct;
      zapi('visual_answer', payload);
    }

    var impl = null;
    try {
      if (kind === 'order') impl = buildOrderLab(lab, ctlRoot, state, recordLab);
      else if (kind === 'lever') impl = buildLeverLab(lab, ctlRoot, state, recordLab);
      else if (kind === 'ramp') impl = buildRampLab(lab, ctlRoot, state, recordLab);
      else if (kind === 'circuit') impl = buildCircuitLab(lab, ctlRoot, state, recordLab);
      else impl = buildSliderLab(lab, ctlRoot, state, recordLab);
    } catch (e) { impl = null; }
    if (!impl) return null;

    impl.setEnabled(!state.locked);

    if (gate) {
      predict.forEach(function (opt, i) {
        var b = mkBtn(opt, 'zlv-opt zl-gate-opt', function () {
          if (!state.locked) return;
          state.locked = false;
          var correct = predictAns == null ? null : i === predictAns;
          qsa('.zl-gate-opt', gateOpts).forEach(function (x, j) {
            x.disabled = true;
            x.classList.toggle('is-chosen', j === i);
            x.classList.toggle('is-correct', predictAns === j);
            x.classList.toggle('is-wrong', j === i && correct === false);
          });
          body.classList.remove('zl-locked');
          impl.setEnabled(true);
          gateFb.hidden = false;
          gateFb.className = 'zlv-feedback zl-gate-note ' + (correct === true ? 'is-good' : (correct === false ? 'is-bad' : ''));
          gateFb.textContent = correct === true ? 'Good prediction. Now test it with the lab.' :
            (correct === false ? ('Prediction locked. The model answer is ' + predict[predictAns] + '. Now test it.') :
              'Prediction locked. Now test it with the lab.');
          zapi('visual_answer', {
            kind: 'predict', answer: i, correct: correct == null ? undefined : correct,
            detail: kind + '_lab'
          });
        }, { 'aria-label': opt });
        gateOpts.appendChild(b);
      });
      gateBox.appendChild(gateOpts);
      gateBox.appendChild(gateFb);
    }

    var foot = el('div', 'zl-row zl-lab-foot');
    var askBtn = mkBtn('What should I notice?', 'zlv-btn is-primary zl-ask-lab', function () {
      if (state.locked) {
        ztoast('Lock in your prediction first.');
        if (gateBox) { try { gateBox.scrollIntoView({ block: 'nearest' }); } catch (e) {} }
        return;
      }
      var sum = '';
      try { sum = impl.summary(); } catch (e) { sum = ''; }
      recordLab(sum, 'ask');
      zask('I tried the ' + kind + ' mini lab' + (lab.question ? ' (' + lab.question + ')' : '') + '. ' + sum + '. What should I notice, and what would change if I changed one thing?');
    });
    foot.appendChild(askBtn);
    panel.appendChild(foot);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Snap and Mark
   * ------------------------------------------------------------------ */

  var MARK_PIN_POS = [[22, 24], [68, 28], [40, 62], [76, 68], [15, 76], [52, 17]];

  function extractBgUrl(node) {
    try {
      var bg = node && node.style ? node.style.backgroundImage : '';
      if (!bg) return '';
      var m = String(bg).match(/url\((['"]?)([^'")]+)\1\)/);
      return m ? m[2] : '';
    } catch (e) { return ''; }
  }

  function findMarkImage(row) {
    if (!row) return '';
    var userRow = null;
    var prev = row.previousElementSibling;
    while (prev) {
      if (prev.classList && prev.classList.contains('msg') && prev.classList.contains('user')) { userRow = prev; break; }
      prev = prev.previousElementSibling;
    }
    var roots = [];
    if (userRow) roots.push(userRow);
    roots.push(row);
    var imgs = [];
    roots.forEach(function (root) { qsa('img', root).forEach(function (im) { imgs.push(im); }); });
    for (var i = 0; i < imgs.length; i++) {
      var im = imgs[i];
      if (im.closest && im.closest('.zl-, .avatar, .ai-avatar, .msg-avatar, .diagram-card, .top-art-thumb')) continue;
      var src = im.getAttribute('src') || im.currentSrc || '';
      if (!src || /^data:image\/svg/i.test(src)) continue;
      return src;
    }
    var attrs = ['data-preview-url', 'data-preview', 'data-image', 'data-img', 'data-url', 'data-src'];
    var found = '';
    roots.forEach(function (root) {
      if (found) return;
      qsa('[data-preview-url],[data-preview],[data-image],[data-img],[data-url],[data-src]', root).forEach(function (n) {
        if (found) return;
        for (var a = 0; a < attrs.length; a++) {
          var v = n.getAttribute(attrs[a]);
          if (v && (/^(https?:|blob:|data:image|\/)/i.test(v) || /\.(png|jpe?g|webp|gif|bmp|svg)(\?|$)/i.test(v))) { found = v; return; }
        }
      });
    });
    if (found) return found;
    roots.forEach(function (root) {
      qsa('.bubble, .msg-files, .msg-file, .zvo-upload-chip', root).forEach(function (n) {
        if (found) return;
        var u = extractBgUrl(n);
        if (u) found = u;
      });
    });
    return found;
  }

  function mountMarksPanel(row, visual, lesson) {
    var raw = (visual && visual.marks) || (lesson && lesson.marks) || null;
    var marks = normalizeMarks(raw);
    if (!marks.length) return null;
    var panel = el('section', 'zl-panel zl-marks');
    panel.setAttribute('aria-label', 'Snap and mark');
    var badge = el('span', 'zl-count-badge', marks.length + (marks.length === 1 ? ' mark' : ' marks'));
    panel.appendChild(panelHead('Snap and mark', marks.length + (marks.length === 1 ? ' mark on your work' : ' marks on your work'), badge));
    var instr = el('p', 'zl-pop-desc is-muted', 'Tap a numbered mark to hear the reasoning, then retry from the first leak.');
    panel.appendChild(instr);

    var imgUrl = findMarkImage(row);
    var list = el('div', 'zl-mark-list');
    list.hidden = !!imgUrl;
    var pinBtns = [];
    var listBtns = [];
    var noteBox = el('div', 'zl-mark-note');
    noteBox.hidden = true;
    noteBox.setAttribute('aria-live', 'polite');

    function setActive(idx) {
      pinBtns.forEach(function (b, j) { b.classList.toggle('is-active', j === idx); });
      listBtns.forEach(function (b, j) { b.classList.toggle('is-active', j === idx); });
    }
    function selectMark(idx) {
      var m = marks[idx];
      if (!m) return;
      setActive(idx);
      noteBox.hidden = false;
      noteBox.textContent = '';
      noteBox.appendChild(el('div', 'zlv-kicker', 'Mark ' + m.n));
      noteBox.appendChild(el('div', 'zl-pop-title', m.label));
      if (m.note) noteBox.appendChild(el('p', 'zl-pop-desc', m.note));
      else noteBox.appendChild(el('p', 'zl-pop-desc is-muted', 'Ask Zivo about this mark to hear the reasoning.'));
      var r = el('div', 'zl-row');
      r.appendChild(mkBtn('Ask about this mark', 'zlv-btn zl-ask-mark', function () {
        zask('About mark ' + m.n + ' (' + m.label + ') on my work' + (m.note ? ': ' + m.note : '') + '. Ask me one question to check I understand.');
      }));
      r.appendChild(mkBtn('Close', 'zlv-btn zl-mark-close', function () {
        noteBox.hidden = true;
        noteBox.textContent = '';
        setActive(-1);
      }));
      noteBox.appendChild(r);
    }

    marks.forEach(function (m, i) {
      var b = mkBtn('', 'zl-mark-row', function () { selectMark(i); }, { 'aria-label': 'Mark ' + m.n + ': ' + m.label });
      b.appendChild(el('span', 'zl-mark-num', String(m.n)));
      b.appendChild(el('span', 'zl-mark-label', m.label));
      list.appendChild(b);
      listBtns.push(b);
    });

    if (imgUrl) {
      var stage = el('div', 'zl-marks-stage');
      var img = el('img', 'zl-marks-img');
      img.alt = 'Uploaded work with numbered marks';
      img.loading = 'lazy';
      var pins = el('div', 'zl-marks-pins');
      marks.forEach(function (m, i) {
        var pos = MARK_PIN_POS[i % MARK_PIN_POS.length];
        var b = mkBtn(String(m.n), 'zl-mark-pin', function () { selectMark(i); }, { 'aria-label': 'Mark ' + m.n + ': ' + m.label });
        b.style.left = pos[0] + '%';
        b.style.top = pos[1] + '%';
        pins.appendChild(b);
        pinBtns.push(b);
      });
      stage.appendChild(img);
      stage.appendChild(pins);
      img.addEventListener('error', function () {
        if (stage.parentNode) stage.parentNode.removeChild(stage);
        list.hidden = false;
        instr.textContent = 'Photo preview is not shown here, so the marks are listed below. Tap a mark to hear the reasoning.';
      });
      img.addEventListener('load', function () {
        if (!img.naturalWidth) {
          if (stage.parentNode) stage.parentNode.removeChild(stage);
          list.hidden = false;
          instr.textContent = 'Photo preview is not shown here, so the marks are listed below. Tap a mark to hear the reasoning.';
        }
      });
      img.src = imgUrl;
      panel.appendChild(stage);
    }
    panel.appendChild(list);
    panel.appendChild(noteBox);

    var leak = marks[0];
    var leakRe = /(leak|slip|sign|drop|wrong|error|mistake|misstep|breaks?|falls?|cancel|forget|negative)/i;
    for (var i = 0; i < marks.length; i++) {
      if (leakRe.test(marks[i].label + ' ' + marks[i].note)) { leak = marks[i]; break; }
    }
    var foot = el('div', 'zl-row zl-marks-foot');
    var retryBtn = mkBtn('Retry from leak', 'zlv-btn is-primary zl-retry-leak', function () {
      zask('Let us retry from the leak: mark ' + leak.n + ' (' + leak.label + ')' + (leak.note ? ' - ' + leak.note : '') + '. Give me one small hint first, then let me redo that step myself.');
    }, { title: 'Earliest leak: ' + leak.label });
    foot.appendChild(retryBtn);
    panel.appendChild(foot);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Whiteboard co-solve (modal + board panel)
   * ------------------------------------------------------------------ */

  var WB_NOTE_POS = [[0.16, 0.16], [0.62, 0.2], [0.32, 0.56], [0.75, 0.6], [0.2, 0.8], [0.56, 0.78]];
  var wb = { open: false, modal: null, cleanup: null };

  function latestBoardNotes() {
    var rows = qsa('#thread .msg.ai');
    for (var i = rows.length - 1; i >= 0; i--) {
      var v = visualFor(lessonFor(rows[i]));
      if (v && Array.isArray(v.whiteboard_notes)) {
        var n = normalizeNotes(v.whiteboard_notes);
        if (n.length) return n;
      }
    }
    return [];
  }

  function openVisualModal(opts) {
    opts = opts || {};
    var Z = ZL();
    if (Z && typeof Z.openModal === 'function') {
      try {
        var m = Z.openModal(opts);
        if (m && m.body) return { overlay: m.overlay || null, card: m.card || null, body: m.body, close: m.close || function () {}, local: false };
      } catch (e) {}
    }
    var overlay = el('div', 'zl-vis-overlay');
    var card = el('div', 'zl-vis-modal');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-label', opts.title || 'Dialog');
    var head = el('div', 'zl-vis-modal-head');
    var tx = el('div', null);
    tx.appendChild(el('div', 'zlv-kicker', opts.kicker || 'Zivo'));
    tx.appendChild(el('h3', 'zl-vis-modal-title', opts.title || ''));
    head.appendChild(tx);
    var closeBtn = mkBtn('Close', 'zlv-btn zl-vis-modal-x', function () { close(); });
    head.appendChild(closeBtn);
    card.appendChild(head);
    var bodyWrap = el('div', 'zl-vis-modal-body');
    if (opts.body) bodyWrap.appendChild(opts.body);
    card.appendChild(bodyWrap);
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    var keyHandler = function (e) { if (e.key === 'Escape') { e.preventDefault(); close(); } };
    document.addEventListener('keydown', keyHandler);
    var closed = false;
    function close() {
      if (closed) return;
      closed = true;
      document.removeEventListener('keydown', keyHandler);
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
      try { if (typeof opts.onClose === 'function') opts.onClose(); } catch (e) {}
    }
    overlay.addEventListener('click', function (e) { if (e.target === overlay) close(); });
    try { card.setAttribute('tabindex', '-1'); card.focus({ preventScroll: true }); } catch (e) {}
    return { overlay: overlay, card: card, body: bodyWrap, close: close, local: true };
  }

  function fallbackDownload(blob) {
    try {
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'whiteboard.png';
      a.style.display = 'none';
      document.body.appendChild(a);
      a.click();
      setTimeout(function () {
        try { if (a.parentNode) a.parentNode.removeChild(a); } catch (e) {}
        try { URL.revokeObjectURL(url); } catch (e) {}
      }, 1500);
    } catch (e) {}
  }

  function openWhiteboard(detail) {
    detail = isObj(detail) ? detail : {};
    if (wb.open) {
      var liveOv = wb.modal ? (wb.modal.overlay || wb.modal.card) : null;
      var stillThere = false;
      try { stillThere = !!(liveOv && liveOv.isConnected); } catch (e) { stillThere = false; }
      if (stillThere) return;
      try { if (wb.cleanup) wb.cleanup(); } catch (e) {}
    }
    var notesIn = [];
    if (Array.isArray(detail.notes)) notesIn = normalizeNotes(detail.notes);
    else if (detail.lesson) { var lv = visualFor(detail.lesson); if (lv) notesIn = normalizeNotes(lv.whiteboard_notes); }
    if (!notesIn.length) notesIn = latestBoardNotes();

    var body = el('div', 'zl-wb');
    var grid = el('div', 'zl-wb-grid');
    var left = el('div', 'zl-wb-left');
    var side = el('div', 'zl-wb-side');
    var tools = el('div', 'zl-wb-tools');
    var W = 720, H = 480;

    var notes = notesIn.map(function (t, i) {
      var pos = WB_NOTE_POS[i % WB_NOTE_POS.length];
      return { text: t, x: pos[0], y: pos[1], user: false };
    });
    var pendingPos = null;
    var currentColor = '#1f2937';
    var eraser = false;
    var noteMode = false;
    var saveBusy = false;
    var undoStack = [];
    var drawing = false, lastPt = null, activePointer = null;

    var swatchBtns = [];
    var swatches = [
      { name: 'Ink', color: '#1f2937', cls: 'is-ink' },
      { name: 'Blue', color: '#2c65e9', cls: 'is-blue' },
      { name: 'Red', color: '#c0392b', cls: 'is-red' },
      { name: 'Green', color: '#1f8a5b', cls: 'is-green' }
    ];
    swatches.forEach(function (sw, i) {
      var b = mkBtn(' ', 'zl-swatch ' + sw.cls + (i === 0 ? ' is-active' : ''), function () { setColor(sw.color, i); }, { 'aria-label': 'Pen colour: ' + sw.name, 'aria-pressed': i === 0 ? 'true' : 'false' });
      swatchBtns.push(b);
      tools.appendChild(b);
    });
    var eraserBtn = mkBtn('Eraser', 'zlv-btn zl-wb-eraser', function () { setEraser(!eraser); }, { 'aria-pressed': 'false' });
    var noteBtn = mkBtn('Pin note', 'zlv-btn zl-wb-notebtn', function () { setNoteMode(!noteMode); }, { 'aria-pressed': 'false' });
    var undoBtn = mkBtn('Undo', 'zlv-btn zl-wb-undo', function () { undo(); }, { 'aria-label': 'Undo last stroke' });
    var clearBtn = mkBtn('Clear', 'zlv-btn zl-wb-clear', function () { clearCanvas(); }, { 'aria-label': 'Clear the whiteboard' });
    tools.appendChild(eraserBtn);
    tools.appendChild(noteBtn);
    tools.appendChild(undoBtn);
    tools.appendChild(clearBtn);
    left.appendChild(tools);

    var stage = el('div', 'zl-wb-stage');
    var canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    canvas.className = 'zl-wb-canvas';
    canvas.setAttribute('aria-label', 'Whiteboard canvas. Draw your working with a mouse, finger or pen.');
    canvas.setAttribute('role', 'img');
    canvas.tabIndex = 0;
    stage.appendChild(canvas);
    var pinsLayer = el('div', 'zl-wb-pins');
    pinsLayer.setAttribute('aria-hidden', 'true');
    stage.appendChild(pinsLayer);
    left.appendChild(stage);

    var noteHint = el('p', 'zl-pop-desc is-muted zl-wb-hint', '');
    noteHint.hidden = true;
    left.appendChild(noteHint);

    var form = el('div', 'zl-wb-noteform');
    form.hidden = true;
    var noteInput = el('input', 'zlv-input zl-wb-note-input');
    noteInput.type = 'text';
    noteInput.placeholder = 'What should Zivo know about this spot?';
    noteInput.setAttribute('aria-label', 'Note text');
    noteInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); addPendingNote(); }
    });
    var addNoteBtn = mkBtn('Add note', 'zlv-btn is-primary zl-wb-note-add', function () { addPendingNote(); });
    var cancelNoteBtn = mkBtn('Cancel', 'zlv-btn zl-wb-note-cancel', function () { pendingPos = null; form.hidden = true; });
    form.appendChild(noteInput);
    form.appendChild(addNoteBtn);
    form.appendChild(cancelNoteBtn);
    left.appendChild(form);

    var ctx = null;
    try { ctx = canvas.getContext('2d'); } catch (e) { ctx = null; }

    function paintBg() {
      if (!ctx) return;
      try {
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, W, H);
        ctx.strokeStyle = '#e6ebf5';
        ctx.lineWidth = 1;
        for (var x = 0; x <= W; x += 40) {
          ctx.beginPath(); ctx.moveTo(x + 0.5, 0); ctx.lineTo(x + 0.5, H); ctx.stroke();
        }
        for (var y = 0; y <= H; y += 40) {
          ctx.beginPath(); ctx.moveTo(0, y + 0.5); ctx.lineTo(W, y + 0.5); ctx.stroke();
        }
      } catch (e) {}
    }

    function syncTools() {
      if (undoBtn) undoBtn.disabled = undoStack.length === 0;
    }
    function pushUndo() {
      if (!ctx) return;
      try {
        undoStack.push(ctx.getImageData(0, 0, W, H));
        if (undoStack.length > 18) undoStack.shift();
      } catch (e) {}
      syncTools();
    }
    function undo() {
      if (!undoStack.length || !ctx) return;
      var snap = undoStack.pop();
      try { ctx.putImageData(snap, 0, 0); } catch (e) {}
      syncTools();
    }
    function clearCanvas() {
      if (!ctx) return;
      pushUndo();
      paintBg();
      syncTools();
    }

    function setColor(color, swatchIdx) {
      if (swatchIdx >= 0) {
        currentColor = color;
        eraser = false;
      }
      swatchBtns.forEach(function (b, i) {
        var on = swatchIdx >= 0 && i === swatchIdx;
        b.classList.toggle('is-active', on || (eraser === false && swatchIdx < 0 && swatches[i].color === currentColor));
        b.setAttribute('aria-pressed', (on || (eraser === false && swatchIdx < 0 && swatches[i].color === currentColor)) ? 'true' : 'false');
      });
      eraserBtn.classList.toggle('is-active', eraser);
      eraserBtn.setAttribute('aria-pressed', eraser ? 'true' : 'false');
    }
    function setEraser(on) {
      eraser = !!on;
      if (eraser) {
        swatchBtns.forEach(function (b) { b.classList.remove('is-active'); b.setAttribute('aria-pressed', 'false'); });
      } else {
        setColor(currentColor, -1);
      }
      eraserBtn.classList.toggle('is-active', eraser);
      eraserBtn.setAttribute('aria-pressed', eraser ? 'true' : 'false');
    }
    function setNoteMode(on) {
      noteMode = !!on;
      if (!noteMode) { pendingPos = null; form.hidden = true; }
      noteBtn.classList.toggle('is-active', noteMode);
      noteBtn.setAttribute('aria-pressed', noteMode ? 'true' : 'false');
      stage.classList.toggle('zl-pinning', noteMode);
      noteHint.hidden = !noteMode;
      noteHint.textContent = noteMode ? 'Pin note mode: tap the board where your note belongs.' : '';
      if (noteMode) { ztoast('Tap the board where your note belongs.'); }
    }

    function renderNotes() {
      pinsLayer.textContent = '';
      notes.forEach(function (n, i) {
        var pin = el('div', 'zl-wb-pin', String(i + 1));
        pin.style.left = (clamp(n.x, 0, 1) * 100).toFixed(1) + '%';
        pin.style.top = (clamp(n.y, 0, 1) * 100).toFixed(1) + '%';
        pinsLayer.appendChild(pin);
      });
      var noteList = qs('.zl-wb-notes', side);
      if (!noteList) return;
      noteList.textContent = '';
      if (!notes.length) {
        noteList.appendChild(el('p', 'zl-pop-desc is-muted', 'No notes yet. Tap Pin note, then tap the board to pin one.'));
        return;
      }
      notes.forEach(function (n, i) {
        var rowN = el('div', 'zl-wb-note-row');
        rowN.appendChild(el('span', 'zl-wb-note-num', String(i + 1)));
        rowN.appendChild(el('span', 'zl-wb-note-text', n.text));
        var rm = mkBtn('x', 'zlv-btn zl-wb-note-rm', function () {
          notes.splice(i, 1);
          renderNotes();
        }, { 'aria-label': 'Remove note ' + (i + 1) });
        rowN.appendChild(rm);
        noteList.appendChild(rowN);
      });
    }

    function addPendingNote() {
      var text = normSpace(noteInput.value);
      if (!pendingPos) { ztoast('Tap the board first to choose where the note goes.'); form.hidden = true; return; }
      if (!text) { noteInput.focus(); return; }
      notes.push({ text: text, x: pendingPos.x, y: pendingPos.y, user: true });
      pendingPos = null;
      noteInput.value = '';
      form.hidden = true;
      setNoteMode(false);
      renderNotes();
    }

    function ptFromEvent(e) {
      var r = canvas.getBoundingClientRect();
      var w = Math.max(1, r.width), h = Math.max(1, r.height);
      return { x: (e.clientX - r.left) / w * W, y: (e.clientY - r.top) / h * H };
    }
    function beginNoteAt(x, y) {
      pendingPos = { x: clamp(x / W, 0, 1), y: clamp(y / H, 0, 1) };
      noteMode = false;
      noteBtn.classList.remove('is-active');
      noteBtn.setAttribute('aria-pressed', 'false');
      stage.classList.remove('zl-pinning');
      noteHint.hidden = true;
      form.hidden = false;
      noteInput.value = '';
      try { noteInput.focus(); } catch (e) {}
    }
    function onDown(e) {
      if (e.button !== undefined && e.button !== 0 && e.pointerType === 'mouse') return;
      var p = ptFromEvent(e);
      if (noteMode) { e.preventDefault(); beginNoteAt(p.x, p.y); return; }
      if (!ctx) return;
      e.preventDefault();
      pushUndo();
      drawing = true;
      activePointer = e.pointerId;
      lastPt = p;
      try { canvas.setPointerCapture(e.pointerId); } catch (err) {}
      ctx.strokeStyle = eraser ? '#ffffff' : currentColor;
      ctx.fillStyle = ctx.strokeStyle;
      ctx.lineWidth = eraser ? 20 : 3.2;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.beginPath();
      ctx.arc(p.x, p.y, ctx.lineWidth / 2, 0, Math.PI * 2);
      ctx.fill();
    }
    function onMove(e) {
      if (!drawing || !ctx) return;
      if (activePointer != null && e.pointerId !== activePointer) return;
      var p = ptFromEvent(e);
      ctx.beginPath();
      ctx.moveTo(lastPt.x, lastPt.y);
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
      lastPt = p;
    }
    function onUp(e) {
      if (!drawing) return;
      drawing = false;
      activePointer = null;
      try { canvas.releasePointerCapture(e.pointerId); } catch (err) {}
    }
    canvas.addEventListener('pointerdown', onDown);
    canvas.addEventListener('pointermove', onMove);
    canvas.addEventListener('pointerup', onUp);
    canvas.addEventListener('pointercancel', onUp);
    canvas.addEventListener('pointerleave', function (e) {
      if (drawing && e.pointerType === 'mouse') { drawing = false; activePointer = null; }
    });
    canvas.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    side.appendChild(el('div', 'zlv-kicker', 'Board notes'));
    var noteListEl = el('div', 'zl-wb-notes');
    side.appendChild(noteListEl);

    var saveBtn = mkBtn('Save & ask Zivo', 'zlv-btn is-primary zl-wb-save', function () { saveAsk(); });
    var hint = el('p', 'zl-pop-desc is-muted', 'Zivo reads your board, circles the first slip, and asks one next-step question.');
    side.appendChild(saveBtn);
    side.appendChild(hint);

    grid.appendChild(left);
    grid.appendChild(side);
    body.appendChild(grid);

    paintBg();
    syncTools();
    renderNotes();
    setColor('#1f2937', 0);

    function buildPrompt() {
      var p = WHITEBOARD_PROMPT;
      if (notes.length) {
        p += '\n\nMy notes on the board: ' + notes.map(function (n, i) { return (i + 1) + ') ' + n.text; }).join(' ');
      }
      return p;
    }

    function saveAsk() {
      if (saveBusy) return;
      saveBusy = true;
      saveBtn.disabled = true;
      saveBtn.textContent = 'Uploading...';
      function fail(msg) {
        saveBusy = false;
        saveBtn.disabled = false;
        saveBtn.textContent = 'Save & ask Zivo';
        if (msg) ztoast(msg);
      }
      function handleBlob(blob) {
        if (!blob) { fail('Could not export the whiteboard.'); return; }
        var file = null;
        try { file = new File([blob], 'whiteboard.png', { type: 'image/png' }); } catch (e) { file = null; }
        var up = window.ZivoUpload;
        if (!file || !up || typeof up.addFiles !== 'function') {
          fallbackDownload(blob);
          fail('Image upload is not available, so your whiteboard was downloaded instead.');
          return;
        }
        var added = null;
        try { added = up.addFiles([file]); } catch (e) { added = null; }
        Promise.resolve(added).then(function (res) {
          if (Array.isArray(res) && res.length === 0) {
            fallbackDownload(blob);
            fail('Uploads are not ready, so your whiteboard was downloaded instead.');
            return;
          }
          var prompt = buildPrompt();
          try { if (wb.modal && typeof wb.modal.close === 'function') wb.modal.close(); } catch (e) {}
          try { if (wb.cleanup) wb.cleanup(); } catch (e) {}
          zask(prompt);
        }, function () {
          fallbackDownload(blob);
          fail('Upload failed, so your whiteboard was downloaded instead.');
        });
      }
      try {
        if (canvas.toBlob) canvas.toBlob(handleBlob, 'image/png');
        else fail('Could not export the whiteboard.');
      } catch (e) { fail('Could not export the whiteboard.'); }
    }

    var closed = false;
    function cleanup() {
      if (closed) return;
      closed = true;
      wb.open = false;
      wb.modal = null;
      wb.cleanup = null;
    }
    wb.open = true;
    var modal = openVisualModal({
      title: 'Whiteboard co-solve',
      kicker: 'Draw it together',
      wide: true,
      body: body,
      onClose: function () { cleanup(); }
    });
    wb.modal = modal;
    wb.cleanup = cleanup;
  }

  function mountBoardPanel(row, visual, lesson) {
    var notes = normalizeNotes(visual && visual.whiteboard_notes);
    var panel = el('section', 'zl-panel zl-board');
    panel.setAttribute('aria-label', 'Whiteboard co-solve');
    panel.appendChild(panelHead('Whiteboard co-solve', 'Sketch it out together'));
    panel.appendChild(el('p', 'zl-pop-desc', normSpace(visual.board_hint || visual.question || 'Draw your working on a whiteboard. Zivo reads it, circles the first slip, and asks one next-step question.')));
    if (notes.length) {
      panel.appendChild(el('div', 'zl-subhead', 'Notes on the board'));
      var list = el('div', 'zl-board-notes');
      notes.forEach(function (n, i) {
        var r = el('div', 'zl-board-note');
        r.appendChild(el('span', 'zl-mark-num', String(i + 1)));
        r.appendChild(el('span', null, n));
        list.appendChild(r);
      });
      panel.appendChild(list);
    }
    var ctrls = el('div', 'zl-row');
    ctrls.appendChild(mkBtn('Open whiteboard', 'zlv-btn is-primary zl-board-open', function () {
      openWhiteboard({ notes: notes, lesson: lesson });
    }));
    panel.appendChild(ctrls);
    return panel;
  }

  /* ------------------------------------------------------------------ *
   *  Figure lens on image attachments
   * ------------------------------------------------------------------ */

  function lastAssistantRow() {
    var rows = qsa('#thread .msg.ai');
    return rows.length ? rows[rows.length - 1] : null;
  }

  function hasUserAttachment(row) {
    if (!row) return false;
    try { return !!qs('.msg-files, .msg-file, .zvo-upload-chip, .bubble img', row); } catch (e) { return false; }
  }

  function figureLensPrompt(row) {
    var lesson = row ? lessonFor(row) : null;
    var v = visualFor(lesson);
    if (v && v.explain_prompt) {
      var t = plain(v.explain_prompt);
      if (t) return t;
    }
    return FIGURE_LENS_PROMPT;
  }

  function scanFigureLensRow(row) {
    if (!isEl(row)) return;
    if (row.classList.contains('user')) {
      if (row.dataset.zlFigLens === '1') return;
      if (!hasUserAttachment(row)) return;
      var bubble = qs('.bubble', row) || row;
      var btn = mkBtn('Figure lens', 'zlv-chip zl-figure-lens', function () {
        zask(figureLensPrompt(lastAssistantRow()));
      }, { 'aria-label': 'Explain this figure with Zivo' });
      bubble.appendChild(btn);
      row.dataset.zlFigLens = '1';
      return;
    }
    if (!row.classList.contains('ai')) return;
    if (row.dataset.zlFigLens === '1') return;
    var imgs = qsa('.ai-body img', row).filter(function (im) {
      if (im.closest && im.closest('.diagram-card, .zl-, .avatar, .ai-avatar')) return false;
      return true;
    });
    if (!imgs.length) return;
    var prompt = figureLensPrompt(row);
    var b = mkBtn('Figure lens', 'zlv-chip zl-figure-lens', function () { zask(prompt); }, { 'aria-label': 'Explain this figure with Zivo' });
    var body = qs('.ai-body', row);
    if (body) {
      var anchor = qs('.reply-actions', body);
      if (anchor) body.insertBefore(b, anchor);
      else body.appendChild(b);
    } else {
      row.appendChild(b);
    }
    row.dataset.zlFigLens = '1';
  }

  /* ------------------------------------------------------------------ *
   *  Row mounting: diagram layer + lesson visual panels
   * ------------------------------------------------------------------ */

  function mountRow(row, opts) {
    if (!isEl(row)) return;
    if (row.classList.contains('user')) {
      try { scanFigureLensRow(row); } catch (e) {}
      return;
    }
    if (!row.classList.contains('ai')) return;
    var rs = rowStateOf(row);
    if (opts) { row.__zlOpts = opts; rs.opts = opts; }

    var cards = qsa('.diagram-card', row).filter(function (c) { return !c.classList.contains('diagram-pending'); });
    cards.forEach(function (c) {
      var st = enhanceDiagram(c, row);
      if (st) rs.cardSt = st;
    });
    rs.activeCard = cards.length ? cards[cards.length - 1] : null;

    var lesson = null;
    try { lesson = lessonFor(row, opts || row.__zlOpts); } catch (e) { lesson = null; }
    if (!lesson) { try { scanFigureLensRow(row); } catch (e) {} return; }
    var visual = visualFor(lesson);
    if (!visual) { try { scanFigureLensRow(row); } catch (e) {} return; }

    var kind = String(visual.kind || '').toLowerCase();

    function panelHost() {
      if (rs.container && rs.container.isConnected) return rs.container;
      var body = qs('.ai-body', row) || row;
      var c = el('div', 'zl-visuals');
      var acts = qs('.reply-actions', body);
      if (acts && acts.parentNode === body) body.insertBefore(c, acts);
      else {
        var follow = qs('.reply-followups', body);
        if (follow && follow.parentNode === body) body.insertBefore(c, follow);
        else body.appendChild(c);
      }
      rs.container = c;
      return c;
    }
    function mountPanel(key, fn) {
      if (rs.panels[key] && rs.panels[key].isConnected) return;
      var p = null;
      try { p = fn(); } catch (e) { p = null; }
      if (p) {
        panelHost().appendChild(p);
        rs.panels[key] = p;
      }
    }

    if (figureFor(lesson)) {
      mountPanel('figure', function () { return mountFigurePanel(row, visual, lesson, figureFor(lesson)); });
    }
    if (kind === 'scrub' || stepsFromVisual(visual).length) {
      mountPanel('scrub', function () { return mountScrubPanel(row, visual, lesson); });
    }
    if (isObj(visual.whatif) && normalizeWhatif(visual.whatif)) {
      mountPanel('whatif', function () { return mountWhatifPanel(row, visual); });
    }
    if (kind === 'lab' || isObj(visual.lab)) {
      mountPanel('lab', function () { return mountLabPanel(row, visual, lesson); });
    }
    if (kind === 'mnemonic' || isObj(visual.mnemonic)) {
      mountPanel('mnemonic', function () { return mountMnemonicPanel(row, visual, lesson); });
    }
    if (kind === 'plate' || isObj(visual.plate)) {
      mountPanel('plate', function () { return mountPlatePanel(row, visual, lesson); });
    }
    if (isObj(visual.figure)) {
      /* already handled by figureFor above when present */
    }
    if (kind === 'marks' || (Array.isArray(visual.marks) && visual.marks.length)) {
      mountPanel('marks', function () { return mountMarksPanel(row, visual, lesson); });
    }
    if (kind === 'board') {
      mountPanel('board', function () { return mountBoardPanel(row, visual, lesson); });
    }
    try { scanFigureLensRow(row); } catch (e) {}
  }

  /* ------------------------------------------------------------------ *
   *  Hooks: addAssistant, ZL.onReply, playAnswer, observer, events
   * ------------------------------------------------------------------ */

  function installAddAssistantWrapper() {
    if (typeof window.addAssistant !== 'function' || window.__zivoVisualAddWrapped) return false;
    var orig = window.addAssistant;
    window.__zivoVisualAddWrapped = true;
    window.addAssistant = function (text, b64, effort, quiz, diagram, diagramJob, opts) {
      var reveal = orig.apply(this, arguments);
      try {
        var thread = document.getElementById('thread');
        var row = thread && thread.lastElementChild;
        if (row && row.classList && row.classList.contains('ai')) {
          row.__zlOpts = opts || {};
          mountRow(row, opts || {});
        }
      } catch (e) {}
      return reveal;
    };
    return true;
  }

  function installZLHooks() {
    var Z = ZL();
    if (!Z) return false;
    if (!zlReplyHooked && typeof Z.onReply === 'function') {
      try {
        Z.onReply(function (row, opts) {
          try {
            if (opts && row) row.__zlOpts = opts;
            mountRow(row, opts);
          } catch (e) {}
        });
        zlReplyHooked = true;
      } catch (e) {}
    }
    if (!zlStateHooked && typeof Z.onState === 'function') {
      try {
        Z.onState(function () { scheduleScan(); });
        zlStateHooked = true;
      } catch (e) {}
    }
    return zlReplyHooked || zlStateHooked;
  }
  var zlReplyHooked = false;
  var zlStateHooked = false;

  function scanAll() {
    var thread = document.getElementById('thread');
    if (!thread) return;
    qsa('.msg.ai', thread).forEach(function (row) {
      try { mountRow(row, row.__zlOpts); } catch (e) {}
    });
    qsa('.msg.user', thread).forEach(function (row) {
      try { scanFigureLensRow(row); } catch (e) {}
    });
  }

  var scanTimer = 0;
  function scheduleScan() {
    if (scanTimer) return;
    scanTimer = setTimeout(function () {
      scanTimer = 0;
      try { scanAll(); } catch (e) {}
    }, 40);
  }

  function onThreadMutations(list) {
    var rows = [], users = [];
    function pushRow(r) { if (r && rows.indexOf(r) < 0) rows.push(r); }
    function pushUser(r) { if (r && users.indexOf(r) < 0) users.push(r); }
    for (var m = 0; m < list.length; m++) {
      var added = list[m].addedNodes || [];
      for (var i = 0; i < added.length; i++) {
        var n = added[i];
        if (n.nodeType !== 1) continue;
        var cn = typeof n.className === 'string' ? n.className : '';
        if (cn.indexOf('zl-') === 0) continue;
        if (n.classList && n.classList.contains('msg')) {
          if (n.classList.contains('ai')) pushRow(n);
          else if (n.classList.contains('user')) pushUser(n);
          continue;
        }
        if (n.classList && n.classList.contains('diagram-card')) {
          var r = n.closest ? n.closest('.msg.ai') : null;
          if (r) pushRow(r);
          continue;
        }
        if (n.querySelector) {
          var dg = n.querySelector('.diagram-card');
          if (dg) {
            var rr = dg.closest ? dg.closest('.msg.ai') : null;
            if (rr) pushRow(rr);
          }
        }
        var ur = n.closest ? n.closest('.msg.user') : null;
        if (ur) pushUser(ur);
      }
    }
    rows.forEach(function (row) { try { mountRow(row, row.__zlOpts); } catch (e) {} });
    users.forEach(function (row) { try { scanFigureLensRow(row); } catch (e) {} });
  }

  var threadObserver = null;
  function observeThread() {
    try {
      var thread = document.getElementById('thread');
      if (thread && typeof MutationObserver === 'function') {
        if (threadObserver) { try { threadObserver.disconnect(); } catch (e) {} }
        threadObserver = new MutationObserver(onThreadMutations);
        threadObserver.observe(thread, { childList: true, subtree: true });
        return true;
      }
    } catch (e) {}
    return false;
  }

  function onWhiteboardEvent(e) {
    try { openWhiteboard(e && e.detail ? e.detail : {}); } catch (err) {}
  }

  function onLabelQuizEvent(e) {
    try {
      var detail = (e && e.detail && typeof e.detail === 'object') ? e.detail : {};
      var card = null, row = null;
      if (detail.card && isEl(detail.card)) {
        card = detail.card.classList && detail.card.classList.contains('diagram-card') ? detail.card : (detail.card.querySelector ? detail.card.querySelector('.diagram-card') : null);
      }
      if (!card && detail.row && isEl(detail.row)) {
        row = detail.row.closest ? (detail.row.closest('.msg.ai') || detail.row) : detail.row;
        card = qs('.diagram-card', row);
      }
      if (!card && detail.messageId != null) {
        var safeId = String(detail.messageId).replace(/"/g, '');
        row = qs('.msg.ai[data-message-id="' + safeId + '"]', document.getElementById('thread'));
        if (row) card = qs('.diagram-card', row);
      }
      if (!card) {
        var rows = qsa('#thread .msg.ai');
        for (var i = rows.length - 1; i >= 0; i--) {
          var c = qs('.diagram-card:not(.diagram-pending)', rows[i]);
          if (c) { card = c; row = rows[i]; break; }
        }
      }
      if (!card) {
        if (detail.prompt) { zask(String(detail.prompt)); return; }
        ztoast('No diagram yet. Ask Zivo to draw one first.');
        return;
      }
      if (!row) row = card.closest ? card.closest('.msg.ai') : null;
      var st = enhanceDiagram(card, row);
      if (!st || !st.items.length) { ztoast('This diagram has no labels to quiz yet.'); return; }
      st.startQuiz();
      try { card.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (err2) {}
    } catch (err) {}
  }

  /* ------------------------------------------------------------------ *
   *  Boot
   * ------------------------------------------------------------------ */

  function boot() {
    try { injectCss(); } catch (e) {}
    try { installAddAssistantWrapper(); } catch (e) {}
    try { installPlayAnswerWrapper(); } catch (e) {}
    try { installZLHooks(); } catch (e) {}
    try {
      document.addEventListener('zl-whiteboard-open', onWhiteboardEvent);
      document.addEventListener('zl-label-quiz', onLabelQuizEvent);
      document.addEventListener('zl-label-diagram-open', onLabelQuizEvent);
      document.addEventListener('zivo-learning-state', scheduleScan);
      document.addEventListener('visibilitychange', function () { if (!document.hidden) scheduleScan(); });
      window.addEventListener('load', scheduleScan);
    } catch (e) {}
    try {
      if (!observeThread() && typeof MutationObserver === 'function') {
        var bootObserver = new MutationObserver(function (list) {
          if (observeThread()) {
            try { bootObserver.disconnect(); } catch (e) {}
          }
          onThreadMutations(list);
        });
        if (document.body) bootObserver.observe(document.body, { childList: true, subtree: true });
      }
    } catch (e) {}
    scanAll();

    var tries = 0;
    var hookIv = setInterval(function () {
      tries++;
      try { installAddAssistantWrapper(); } catch (e) {}
      try { installPlayAnswerWrapper(); } catch (e) {}
      try { installZLHooks(); } catch (e) {}
      if (tries <= 8 || tries % 8 === 0) scheduleScan();
      if (tries >= 40) { clearInterval(hookIv); hookIv = 0; }
    }, 250);
    setInterval(function () {
      if (!document.hidden) scheduleScan();
    }, 2500);
  }

  try {
    window.ZivoVisuals = {
      version: VERSION,
      scan: scheduleScan,
      openWhiteboard: openWhiteboard,
      startLabelQuiz: onLabelQuizEvent
    };
  } catch (e) {}

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { try { boot(); } catch (e) {} });
  } else {
    try { boot(); } catch (e) {}
  }
})();
