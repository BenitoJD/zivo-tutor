/* Zivo practice tools: graph blocks, SQL blocks, worked step checks, SQL lab,
   Anki/TSV import, library replay and printable worksheets. Defensive: does
   nothing when its host globals or pages are missing. */
(function () {
  'use strict';
  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  var PT = {
    seq: 0,
    sqlActive: false,
    sqlLab: { dataset: 'school', query: '', datasets: null, result: null, error: '', loading: false },
    worksheetItems: [],
    worksheetOpener: null,
    replayOpener: null,
    enhancing: false,
    enhanceTimer: 0
  };
  var ALLOWED_REPLAY = ['cloze', 'shortanswer', 'worked', 'sql', 'codereview', 'quiz'];

  function byId(id) { return document.getElementById(id); }
  function make(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function svgMake(tag, attrs, text) {
    var node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        if (attrs[key] !== undefined && attrs[key] !== null) node.setAttribute(key, String(attrs[key]));
      });
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function makeButton(label, cls, onClick, id, ariaLabel) {
    var b = make('button', cls || 'pg-btn is-sm');
    b.type = 'button';
    if (id) b.id = id;
    if (ariaLabel) b.setAttribute('aria-label', ariaLabel);
    var span = make('span', '', label);
    b.appendChild(span);
    if (onClick) b.addEventListener('click', function (ev) {
      try { onClick(ev); } catch (e) {}
    });
    return b;
  }
  function setButtonLabel(btn, text) {
    if (!btn) return;
    var sp = btn.querySelector('span');
    if (sp) sp.textContent = text; else btn.textContent = text;
  }
  function toastSafe(msg) {
    try { if (typeof window.toast === 'function') { window.toast(msg); return; } } catch (e) {}
    try { if (typeof toast === 'function') { toast(msg); return; } } catch (e2) {}
  }
  function focusables(root) {
    if (!root) return [];
    var nodes = root.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])');
    return Array.prototype.slice.call(nodes).filter(function (n) { return !n.hidden && n.getClientRects().length > 0; });
  }
  function trapTab(overlay, ev) {
    if (ev.key !== 'Tab') return;
    var list = focusables(overlay);
    if (!list.length) { ev.preventDefault(); return; }
    var first = list[0], last = list[list.length - 1];
    if (ev.shiftKey && (document.activeElement === first || !overlay.contains(document.activeElement))) {
      ev.preventDefault(); last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault(); first.focus();
    }
  }
  function installBackdropClose(overlay, closeFn) {
    overlay.addEventListener('pointerdown', function (ev) { if (ev.target === overlay) closeFn(); });
    overlay.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') { ev.preventDefault(); closeFn(); return; }
      trapTab(overlay, ev);
    });
  }

  function injectStyles() {
    if (byId('practiceToolsStyles')) return;
    var st = make('style');
    st.id = 'practiceToolsStyles';
    st.textContent = [
      '.pt-graph-svg{width:100%;height:auto;display:block;border:1px solid var(--line,#d9d7ce);border-radius:10px;background:#fff}',
      'html[data-theme="dark"] .pt-graph-svg{background:#0f1219;border-color:rgba(255,255,255,.14)}',
      '.pt-graph-gridline{stroke:#e3e8f0;stroke-width:1}',
      'html[data-theme="dark"] .pt-graph-gridline{stroke:rgba(255,255,255,.09)}',
      '.pt-graph-axis{stroke:#64748b;stroke-width:1.2}',
      'html[data-theme="dark"] .pt-graph-axis{stroke:#8fa0b8}',
      '.pt-graph-tick{fill:#475569;font-size:11px;font-family:system-ui,-apple-system,sans-serif}',
      'html[data-theme="dark"] .pt-graph-tick{fill:#b5c2d6}',
      '.pt-graph-label{fill:#1f2937;font-size:12px;font-weight:650;font-family:system-ui,-apple-system,sans-serif}',
      'html[data-theme="dark"] .pt-graph-label{fill:#e8eef9}',
      '.pt-curve{fill:none;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}',
      '.pt-curve-0{stroke:#1d4ed8}',
      '.pt-curve-1{stroke:#b45309}',
      '.pt-curve-2{stroke:#15803d}',
      'html[data-theme="dark"] .pt-curve-0{stroke:#7aa7ff}',
      'html[data-theme="dark"] .pt-curve-1{stroke:#f0b35c}',
      'html[data-theme="dark"] .pt-curve-2{stroke:#6fd39a}',
      '.pt-point{stroke:#fff;stroke-width:1.2}',
      '.pt-point-0{fill:#1d4ed8}.pt-point-1{fill:#b45309}.pt-point-2{fill:#15803d}',
      '.pt-point-label{fill:#1f2937;font-size:11px;font-family:system-ui,-apple-system,sans-serif}',
      'html[data-theme="dark"] .pt-point-label{fill:#e8eef9}',
      '.pt-graph-legend{display:flex;flex-wrap:wrap;gap:8px 14px;margin-top:8px}',
      '.pt-legend-item{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink,#334155)}',
      '.pt-swatch{display:inline-block;width:16px;height:4px;border-radius:2px}',
      '.pt-swatch-0{background:#1d4ed8}.pt-swatch-1{background:#b45309}.pt-swatch-2{background:#15803d}',
      '.pt-swatch-point{width:9px;height:9px;border-radius:50%;background:#b45309}',
      '.pt-graph-table{margin-top:8px;font-size:12px}',
      '.pt-graph-table summary{cursor:pointer;font-weight:650;color:var(--ink,#334155)}',
      '.pt-graph-table table,.pt-result-table{width:100%;border-collapse:collapse;font-size:12px}',
      '.pt-graph-table th,.pt-graph-table td,.pt-result-table th,.pt-result-table td{border:1px solid var(--line,#d9d7ce);padding:4px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}',
      '.pt-result-wrap{margin-top:8px;max-height:280px;overflow:auto;border:1px solid var(--line,#d9d7ce);border-radius:8px;background:#fff}',
      'html[data-theme="dark"] .pt-result-wrap{background:#0f1219;border-color:rgba(255,255,255,.14)}',
      '.pt-result-table caption{caption-side:top;text-align:left;font-size:12px;font-weight:650;padding:6px 8px;color:var(--ink,#334155)}',
      '.pt-null{color:#8a94a6;font-style:italic}',
      '.pt-sql-card textarea,.pt-sql-lab textarea{width:100%;min-height:110px;padding:9px 10px;border:1px solid var(--line-strong,#cbc9c0);border-radius:8px;background:#fff;color:var(--ink,#1f2937);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:13px;line-height:1.45;resize:vertical}',
      'html[data-theme="dark"] .pt-sql-card textarea,html[data-theme="dark"] .pt-sql-lab textarea{background:#0f1219;border-color:rgba(255,255,255,.18);color:#eef1f8}',
      '.pt-sql-meta{font-size:12px;color:#5b6578;margin:0 0 6px}',
      'html[data-theme="dark"] .pt-sql-meta{color:#9fb0c8}',
      '.pt-sql-actions,.pt-sql-lab-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}',
      '.pt-status{font-size:12.5px;font-weight:650;margin:7px 0 0;line-height:1.45}',
      '.pt-status.is-correct{color:#175736}.pt-status.is-wrong{color:#8a352b}.pt-status.is-error{color:#8a352b}',
      'html[data-theme="dark"] .pt-status.is-correct{color:#8de0ae}',
      'html[data-theme="dark"] .pt-status.is-wrong,html[data-theme="dark"] .pt-status.is-error{color:#ffd4cc}',
      '.pt-worked-steps{margin:8px 0 4px;padding:10px 11px;border:1px solid var(--line,#d9d7ce);border-radius:10px;background:var(--surface-2,#f7f8fa)}',
      'html[data-theme="dark"] .pt-worked-steps{background:#171c25;border-color:rgba(255,255,255,.1)}',
      '.pt-step-check{display:flex;flex-direction:column;gap:5px;padding:8px 0;border-bottom:1px solid var(--line,#e3e5ea)}',
      '.pt-step-check:last-child{border-bottom:0;padding-bottom:0}',
      '.pt-step-title{font-size:12.5px;font-weight:700;color:var(--ink,#1f2937)}',
      'html[data-theme="dark"] .pt-step-title{color:#eef1f8}',
      '.pt-step-row{display:flex;gap:7px;align-items:center;flex-wrap:wrap}',
      '.pt-step-row input{flex:1 1 180px;min-width:0}',
      '.pt-import-card .pt-field{display:flex;flex-direction:column;gap:4px;margin-bottom:8px}',
      '.pt-import-card label{font-size:12px;font-weight:650;color:var(--ink,#334155)}',
      '.pt-import-card input[type="file"],.pt-import-card select,.pt-import-card input[type="text"]{width:100%;min-height:34px;padding:5px 8px;border:1px solid var(--line-strong,#cbc9c0);border-radius:8px;background:#fff;color:var(--ink,#1f2937);font:inherit;font-size:12.5px}',
      'html[data-theme="dark"] .pt-import-card input[type="file"],html[data-theme="dark"] .pt-import-card select,html[data-theme="dark"] .pt-import-card input[type="text"]{background:#0f1219;border-color:rgba(255,255,255,.18);color:#eef1f8}',
      '.pt-modal-overlay{position:fixed;inset:0;z-index:4600;display:flex;align-items:flex-start;justify-content:center;padding:min(6vh,48px) 14px 22px;background:rgba(10,14,24,.5)}',
      '.pt-modal-overlay[hidden]{display:none!important}',
      '.pt-modal-panel{width:min(860px,100%);max-height:calc(100dvh - 54px);display:flex;flex-direction:column;background:var(--surface,#fff);border:1px solid var(--line-strong,#c9c9c3);border-radius:12px;overflow:hidden;outline:none}',
      'html[data-theme="dark"] .pt-modal-panel{background:#14161d;border-color:rgba(255,255,255,.17)}',
      '.pt-modal-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:14px 16px 10px;border-bottom:1px solid var(--line,#d9d7ce)}',
      'html[data-theme="dark"] .pt-modal-head{border-color:rgba(255,255,255,.1)}',
      '.pt-modal-title{margin:0;font-size:17px;font-weight:750;color:var(--ink,#1f2937)}',
      'html[data-theme="dark"] .pt-modal-title{color:#eef1f8}',
      '.pt-modal-kicker{font-size:10.5px;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:#5b6578}',
      '.pt-modal-body{padding:14px 16px 16px;overflow:auto}',
      '.pt-close-btn{min-width:34px;height:34px;padding:0 10px;border:1px solid var(--line-strong,#c9c9c3);border-radius:8px;background:#fff;color:var(--ink,#1f2937);font:inherit;font-weight:700;cursor:pointer}',
      'html[data-theme="dark"] .pt-close-btn{background:#0f1219;border-color:rgba(255,255,255,.18);color:#eef1f8}',
      '.pt-worksheet-controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:12px}',
      '.pt-worksheet-controls label{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;font-weight:650}',
      '.pt-worksheet-sheet{color:#111;background:#fff;padding:4px 2px}',
      '.pt-worksheet-sheet h2{font-size:18px;margin:0 0 6px}',
      '.pt-worksheet-sheet h3{font-size:15px;margin:16px 0 8px}',
      '.pt-worksheet-meta{font-size:12px;color:#333;margin:0 0 12px}',
      '.pt-worksheet-q{padding:10px 0;border-bottom:1px solid #d9d7ce;break-inside:avoid}',
      '.pt-worksheet-q-text{font-size:13.5px;font-weight:650;margin:0 0 6px;line-height:1.5}',
      '.pt-worksheet-opts{margin:0 0 6px;padding:0;list-style:none}',
      '.pt-worksheet-opts li{font-size:13px;line-height:1.65;padding:1px 0}',
      '.pt-worksheet-line{font-size:12px;color:#333;border-bottom:1px solid #bbb;height:20px;margin-top:6px}',
      '.pt-worksheet-answer-key{margin-top:22px;padding-top:14px;border-top:1px solid #999;break-before:page;page-break-before:always}',
      '.pt-worksheet-answer-key h2{font-size:17px;margin:0 0 8px}',
      '.pt-worksheet-answer-key ol{margin:0;padding-left:20px}',
      '.pt-worksheet-answer-key li{font-size:12.5px;line-height:1.55;margin-bottom:5px}',
      '.pt-lab-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.2fr);gap:12px;align-items:start}',
      '@media(max-width:820px){.pt-lab-grid{grid-template-columns:minmax(0,1fr)}}',
      '.pt-lab-schema{margin:6px 0 0;padding:8px 10px;border:1px solid var(--line,#d9d7ce);border-radius:8px;background:var(--surface-2,#f7f8fa);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:11.5px;line-height:1.5;white-space:pre-wrap;max-height:240px;overflow:auto}',
      'html[data-theme="dark"] .pt-lab-schema{background:#0f1219;border-color:rgba(255,255,255,.12)}',
      '@media print{body.pt-printing > *:not(.pt-print-root){display:none!important}.pt-print-root{position:static!important;inset:auto!important;display:block!important;padding:0!important;background:#fff!important;overflow:visible!important}.pt-print-root .pt-modal-panel{display:block!important;max-height:none!important;max-width:none!important;width:100%!important;border:0!important;border-radius:0!important;box-shadow:none!important;overflow:visible!important;background:#fff!important}.pt-print-root .pt-modal-body{overflow:visible!important;padding:0!important}.pt-no-print{display:none!important}.pt-worksheet-answer-key{break-before:page;page-break-before:always}.pt-worksheet-q{break-inside:avoid}}'
    ].join('\n');
    (document.head || document.documentElement).appendChild(st);
    try {
      window.addEventListener('beforeprint', function () {
        var root = document.querySelector('.pt-print-root');
        if (root && !root.hidden) document.body.classList.add('pt-printing');
      });
      window.addEventListener('afterprint', function () { document.body.classList.remove('pt-printing'); });
    } catch (e) {}
  }

  function apiRequest(url, opts) {
    if (typeof window.apiJson === 'function') {
      return window.apiJson(url, opts).catch(function () { return { ok: false, status: 0, data: { error: 'Could not reach Zivo.' } }; });
    }
    return fetch(url, opts || {}).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { ok: !!res.ok && !(data && data.ok === false), status: res.status, data: data || {} }; });
    }).catch(function () { return { ok: false, status: 0, data: { error: 'Could not reach Zivo.' } }; });
  }
  function apiError(res, fallback) {
    return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
  }

  /* ── Safe graph expression parser (no eval, no Function) ───────────── */
  var MATH_CONSTANTS = { pi: Math.PI, e: Math.E, tau: Math.PI * 2 };
  var MATH_FUNCS = {
    sqrt: Math.sqrt,
    cbrt: function (v) { return Math.cbrt ? Math.cbrt(v) : (v < 0 ? -Math.pow(-v, 1 / 3) : Math.pow(v, 1 / 3)); },
    abs: Math.abs,
    round: Math.round,
    floor: Math.floor,
    ceil: Math.ceil,
    sin: Math.sin,
    cos: Math.cos,
    tan: Math.tan,
    asin: Math.asin,
    acos: Math.acos,
    atan: Math.atan,
    atan2: Math.atan2,
    sinh: Math.sinh,
    cosh: Math.cosh,
    tanh: Math.tanh,
    log: function (v) { return Math.log10 ? Math.log10(v) : Math.log(v) / Math.LN10; },
    log10: function (v) { return Math.log10 ? Math.log10(v) : Math.log(v) / Math.LN10; },
    log2: function (v) { return Math.log2 ? Math.log2(v) : Math.log(v) / Math.LN2; },
    ln: Math.log,
    exp: Math.exp,
    degrees: function (v) { return v * 180 / Math.PI; },
    radians: function (v) { return v * Math.PI / 180; },
    min: Math.min,
    max: Math.max,
    hypot: Math.hypot,
    pow: Math.pow,
    root: function (v, n) {
      if (!isFinite(n) || n === 0) return NaN;
      if (v < 0 && Math.abs(n % 2) === 1) return -Math.pow(-v, 1 / n);
      return Math.pow(v, 1 / n);
    },
    factorial: function (v) {
      if (!isFinite(v) || v < 0 || Math.floor(v) !== v || v > 170) return NaN;
      var out = 1;
      for (var i = 2; i <= v; i++) out *= i;
      return out;
    }
  };
  function latexForGraph(src) {
    var s = String(src || '');
    s = s.replace(/[\u2012\u2013\u2014\u2015\u2212]/g, '-');
    s = s.replace(/\u00d7|\u00b7|\u22c5|\u2217/g, '*').replace(/\u00f7/g, '/').replace(/\$/g, '');
    s = s.replace(/\\(?:left|right|,|;|!|:)/g, ' ');
    s = s.replace(/\\operatorname\s*\{([^{}]+)\}/g, '$1');
    s = s.replace(/\\(?:mathrm|text|mathit|mathbf)\s*\{([^{}]*)\}/g, '$1');
    for (var i = 0; i < 12; i++) {
      var next = s.replace(/\\(?:d|t)?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, '(($1)/($2))');
      if (next === s) break;
      s = next;
    }
    for (var j = 0; j < 12; j++) {
      var next2 = s.replace(/\\sqrt\s*\{([^{}]*)\}/g, 'sqrt($1)');
      if (next2 === s) break;
      s = next2;
    }
    s = s.replace(/\\cdot|\\times/g, '*').replace(/\\div/g, '/').replace(/\\pi\b/g, 'pi');
    s = s.replace(/\\([A-Za-z]+)/g, '$1');
    s = s.replace(/\{/g, '(').replace(/\}/g, ')');
    s = s.replace(/^\s*(?:y|[fgh]\s*\(\s*[A-Za-z][A-Za-z0-9_]{0,7}\s*\))\s*=\s*/i, '');
    s = s.replace(/\^/g, '**');
    return s;
  }
  function tokenizeGraph(src) {
    var tokens = [];
    var i = 0;
    while (i < src.length) {
      var ch = src.charAt(i);
      if (/\s/.test(ch)) { i++; continue; }
      if (/[0-9]/.test(ch) || (ch === '.' && /[0-9]/.test(src.charAt(i + 1)))) {
        var m = /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?/.exec(src.slice(i));
        if (!m) return null;
        tokens.push({ k: 'num', v: parseFloat(m[0]) });
        i += m[0].length;
        continue;
      }
      if (/[A-Za-z_]/.test(ch)) {
        var im = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
        if (!im) return null;
        tokens.push({ k: 'id', v: im[0] });
        i += im[0].length;
        continue;
      }
      if (src.slice(i, i + 2) === '**') { tokens.push({ k: 'op', v: '**' }); i += 2; continue; }
      if ('+-*/%(),'.indexOf(ch) >= 0) { tokens.push({ k: 'op', v: ch }); i++; continue; }
      return null;
    }
    return tokens;
  }
  function parseGraphExpr(src) {
    var tokens = tokenizeGraph(latexForGraph(src));
    if (!tokens || !tokens.length) return null;
    var pos = 0;
    function peek() { return tokens[pos] || null; }
    function eatOp(v) {
      var t = peek();
      if (t && t.k === 'op' && t.v === v) { pos++; return true; }
      return false;
    }
    function startsPrimary(t) {
      return !!t && (t.k === 'num' || t.k === 'id' || (t.k === 'op' && t.v === '('));
    }
    function parsePrimary() {
      var t = peek();
      if (!t) return null;
      if (t.k === 'num') { pos++; return { t: 'num', v: t.v }; }
      if (t.k === 'id') {
        pos++;
        var name = t.v;
        var low = name.toLowerCase();
        var next = peek();
        if (next && next.k === 'op' && next.v === '(' && Object.prototype.hasOwnProperty.call(MATH_FUNCS, low)) {
          pos++;
          var args = [];
          if (!eatOp(')')) {
            while (true) {
              var arg = parseAdd();
              if (!arg) return null;
              args.push(arg);
              if (eatOp(',')) continue;
              if (eatOp(')')) break;
              return null;
            }
          }
          return { t: 'call', fn: low, args: args };
        }
        if (Object.prototype.hasOwnProperty.call(MATH_CONSTANTS, low)) return { t: 'num', v: MATH_CONSTANTS[low] };
        if (name === 'x') return { t: 'var' };
        return null;
      }
      if (t.k === 'op' && t.v === '(') {
        pos++;
        var node = parseAdd();
        if (!node || !eatOp(')')) return null;
        return node;
      }
      return null;
    }
    function parsePower() {
      var base = parsePrimary();
      if (!base) return null;
      var t = peek();
      if (t && t.k === 'op' && (t.v === '**')) {
        pos++;
        var exp = parseUnary();
        if (!exp) return null;
        return { t: 'bin', op: '**', a: base, b: exp };
      }
      return base;
    }
    function parseUnary() {
      var t = peek();
      if (t && t.k === 'op' && (t.v === '-' || t.v === '+')) {
        pos++;
        var sub = parseUnary();
        if (!sub) return null;
        return t.v === '-' ? { t: 'un', op: '-', a: sub } : sub;
      }
      return parsePower();
    }
    function parseMul() {
      var node = parseUnary();
      if (!node) return null;
      while (true) {
        var t = peek();
        if (!t) break;
        if (t.k === 'op' && (t.v === '*' || t.v === '/' || t.v === '%')) {
          pos++;
          var right = parseUnary();
          if (!right) return null;
          node = { t: 'bin', op: t.v, a: node, b: right };
        } else if (startsPrimary(t)) {
          var rightImp = parseUnary();
          if (!rightImp) return null;
          node = { t: 'bin', op: '*', a: node, b: rightImp };
        } else break;
      }
      return node;
    }
    function parseAdd() {
      var node = parseMul();
      if (!node) return null;
      while (true) {
        var t = peek();
        if (t && t.k === 'op' && (t.v === '+' || t.v === '-')) {
          pos++;
          var right = parseMul();
          if (!right) return null;
          node = { t: 'bin', op: t.v, a: node, b: right };
        } else break;
      }
      return node;
    }
    var ast = parseAdd();
    if (!ast || pos !== tokens.length) return null;
    return function (x) {
      function evalNode(node) {
        if (!node) return NaN;
        if (node.t === 'num') return node.v;
        if (node.t === 'var') return x;
        if (node.t === 'un') return -evalNode(node.a);
        if (node.t === 'bin') {
          var a = evalNode(node.a), b = evalNode(node.b);
          if (node.op === '+') return a + b;
          if (node.op === '-') return a - b;
          if (node.op === '*') return a * b;
          if (node.op === '/') return a / b;
          if (node.op === '%') return a % b;
          if (node.op === '**') return Math.pow(a, b);
          return NaN;
        }
        if (node.t === 'call') {
          var args = node.args.map(evalNode);
          var fn = MATH_FUNCS[node.fn];
          if (!fn) return NaN;
          try { return fn.apply(null, args); } catch (e) { return NaN; }
        }
        return NaN;
      }
      try { return evalNode(ast); } catch (e) { return NaN; }
    };
  }

  function fmtNum(v) {
    if (!isFinite(v)) return '-';
    if (Math.abs(v) < 1e-10) return '0';
    var abs = Math.abs(v);
    if (abs >= 1e6 || abs < 1e-4) return v.toExponential(2);
    var s = parseFloat(v.toFixed(4)).toString();
    return s;
  }
  function graphRange(raw, fallback) {
    if (Array.isArray(raw) && raw.length === 2) {
      var lo = Number(raw[0]), hi = Number(raw[1]);
      if (isFinite(lo) && isFinite(hi) && hi > lo) return [lo, hi];
    }
    return fallback.slice();
  }
  function pgHead(label, title) {
    try {
      if (typeof window.lbHead === 'function') return window.lbHead(label, title || '');
    } catch (e) {}
    var head = make('div', 'lb-head');
    head.appendChild(make('span', 'lb-kicker', label));
    if (title) head.appendChild(make('span', 'lb-title', title));
    return head;
  }
  function buildGraphSvg(block, uid) {
    var kind = String(block.kind || 'function').toLowerCase();
    var title = String(block.title || (kind === 'numberline' ? 'Number line' : 'Graph'));
    var desc = String(block.description || block.caption || ('Graph of ' + title));
    var isLine = kind === 'numberline';
    var W = 640, H = isLine ? 160 : 360;
    var svg = svgMake('svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': title, class: 'pt-graph-svg', preserveAspectRatio: 'xMidYMid meet' });
    svg.appendChild(svgMake('title', null, title));
    svg.appendChild(svgMake('desc', null, desc));
    var tableDetails = make('details', 'pt-graph-table');
    tableDetails.appendChild(make('summary', '', 'Show data table'));
    if (isLine) {
      var min = Number(block.min), max = Number(block.max), step = Number(block.step);
      if (!isFinite(min) || !isFinite(max) || max <= min) { min = -5; max = 5; }
      if (!isFinite(step) || step <= 0) step = 1;
      var padL = 46, padR = 40, axisY = 86;
      var px = function (val) { return padL + (val - min) / (max - min) * (W - padL - padR); };
      svg.appendChild(svgMake('line', { x1: padL, y1: axisY, x2: W - padR, y2: axisY, class: 'pt-graph-axis' }));
      var tickStep = step;
      var guard = 0;
      while ((max - min) / tickStep > 18 && guard < 20) { tickStep *= 2; guard++; }
      var tvals = [];
      for (var val = min; val <= max + tickStep * 1e-6 && tvals.length < 80; val += tickStep) tvals.push(val);
      tvals.forEach(function (tv) {
        var x = px(tv);
        svg.appendChild(svgMake('line', { x1: x, y1: axisY - 6, x2: x, y2: axisY + 6, class: 'pt-graph-axis' }));
        svg.appendChild(svgMake('text', { x: x, y: axisY + 24, 'text-anchor': 'middle', class: 'pt-graph-tick' }, fmtNum(tv)));
      });
      var marks = Array.isArray(block.marks) ? block.marks.slice(0, 30) : [];
      var table = make('table');
      var thead = make('thead'); var hr = make('tr');
      hr.appendChild(make('th', '', 'Value')); hr.appendChild(make('th', '', 'Label'));
      thead.appendChild(hr); table.appendChild(thead);
      var tbody = make('tbody');
      marks.forEach(function (mark, idx) {
        var mv = Number(mark && typeof mark === 'object' ? (mark.value !== undefined ? mark.value : mark.x) : mark);
        var ml = mark && typeof mark === 'object' && mark.label ? String(mark.label).slice(0, 60) : '';
        var tr = make('tr'); tr.appendChild(make('td', '', fmtNum(mv))); tr.appendChild(make('td', '', ml)); tbody.appendChild(tr);
        if (!isFinite(mv) || mv < min || mv > max) return;
        var mx = px(mv);
        var cy = axisY + ((idx % 2 === 0) ? -28 : 40);
        svg.appendChild(svgMake('line', { x1: mx, y1: axisY, x2: mx, y2: cy, class: 'pt-graph-axis' }));
        svg.appendChild(svgMake('circle', { cx: mx, cy: cy, r: 4.5, class: 'pt-point pt-point-' + (idx % 3) }));
        if (ml) svg.appendChild(svgMake('text', { x: mx, y: cy + (idx % 2 === 0 ? -9 : 17), 'text-anchor': 'middle', class: 'pt-point-label' }, ml));
      });
      table.appendChild(tbody);
      tableDetails.appendChild(table);
      return { svg: svg, table: tableDetails, legend: [] };
    }
    var xr = graphRange(block.x_range, [-10, 10]);
    var yr = graphRange(block.y_range, [-10, 10]);
    var padL2 = 54, padR2 = 20, padT2 = 18, padB2 = 42;
    var plotW = W - padL2 - padR2, plotH = H - padT2 - padB2;
    var mapX = function (x) { return padL2 + (x - xr[0]) / (xr[1] - xr[0]) * plotW; };
    var mapY = function (y) { return padT2 + (yr[1] - y) / (yr[1] - yr[0]) * plotH; };
    for (var gx = 0; gx <= 4; gx++) {
      var gxVal = xr[0] + (xr[1] - xr[0]) * gx / 4;
      var gxPx = mapX(gxVal);
      svg.appendChild(svgMake('line', { x1: gxPx, y1: padT2, x2: gxPx, y2: padT2 + plotH, class: 'pt-graph-gridline' }));
      svg.appendChild(svgMake('text', { x: gxPx, y: H - 16, 'text-anchor': 'middle', class: 'pt-graph-tick' }, fmtNum(gxVal)));
    }
    for (var gy = 0; gy <= 4; gy++) {
      var gyVal = yr[0] + (yr[1] - yr[0]) * gy / 4;
      var gyPx = mapY(gyVal);
      svg.appendChild(svgMake('line', { x1: padL2, y1: gyPx, x2: padL2 + plotW, y2: gyPx, class: 'pt-graph-gridline' }));
      svg.appendChild(svgMake('text', { x: padL2 - 7, y: gyPx + 4, 'text-anchor': 'end', class: 'pt-graph-tick' }, fmtNum(gyVal)));
    }
    var axisYpx = (yr[0] <= 0 && yr[1] >= 0) ? mapY(0) : padT2 + plotH;
    var axisXpx = (xr[0] <= 0 && xr[1] >= 0) ? mapX(0) : padL2;
    svg.appendChild(svgMake('line', { x1: padL2, y1: axisYpx, x2: padL2 + plotW, y2: axisYpx, class: 'pt-graph-axis' }));
    svg.appendChild(svgMake('line', { x1: axisXpx, y1: padT2, x2: axisXpx, y2: padT2 + plotH, class: 'pt-graph-axis' }));
    if (block.x_label) svg.appendChild(svgMake('text', { x: padL2 + plotW / 2, y: H - 3, 'text-anchor': 'middle', class: 'pt-graph-label' }, String(block.x_label).slice(0, 60)));
    if (block.y_label) svg.appendChild(svgMake('text', { x: 13, y: padT2 + plotH / 2, 'text-anchor': 'middle', class: 'pt-graph-label', transform: 'rotate(-90 13 ' + (padT2 + plotH / 2) + ')' }, String(block.y_label).slice(0, 60)));
    var clipId = 'ptGraphClip' + (++PT.seq);
    var defs = svgMake('defs');
    var clip = svgMake('clipPath', { id: clipId });
    clip.appendChild(svgMake('rect', { x: padL2, y: padT2, width: plotW, height: plotH }));
    defs.appendChild(clip); svg.appendChild(defs);
    var clipped = svgMake('g', { 'clip-path': 'url(#' + clipId + ')' });
    svg.appendChild(clipped);
    var curves = Array.isArray(block.curves) ? block.curves.slice(0, 3) : [];
    var legend = [];
    var sampled = [];
    curves.forEach(function (curve, cidx) {
      if (!curve || typeof curve !== 'object') return;
      var label = String(curve.label || (curve.expr ? ('y = ' + curve.expr) : ('Series ' + (cidx + 1)))).slice(0, 60);
      legend.push({ kind: 'curve', cls: 'pt-swatch-' + (cidx % 3), label: label });
      if (typeof curve.expr === 'string' && curve.expr.trim()) {
        var fn = parseGraphExpr(curve.expr);
        if (!fn) { sampled.push({ kind: 'expr', fn: null, label: label }); return; }
        var dParts = [];
        var open = false;
        var prevY = NaN;
        var sampleN = 240;
        for (var si = 0; si < sampleN; si++) {
          var xv = xr[0] + (xr[1] - xr[0]) * si / (sampleN - 1);
          var yv = fn(xv);
          if (typeof yv !== 'number' || !isFinite(yv) || Math.abs(yv) > 1e9) { open = false; prevY = NaN; continue; }
          var jump = isFinite(prevY) && Math.abs(yv - prevY) > Math.max(1, Math.abs(yr[1] - yr[0])) * 25 && (Math.abs(yv) > Math.abs(yr[0]) && Math.abs(yv) > Math.abs(yr[1]));
          if (jump) open = false;
          var pxv = mapX(xv).toFixed(2), pyv = mapY(yv).toFixed(2);
          dParts.push((open ? 'L' : 'M') + pxv + ' ' + pyv);
          open = true; prevY = yv;
        }
        if (dParts.length) clipped.appendChild(svgMake('path', { d: dParts.join(' '), class: 'pt-curve pt-curve-' + (cidx % 3) }));
        sampled.push({ kind: 'expr', fn: fn, label: label });
      } else if (Array.isArray(curve.points)) {
        var pts = curve.points.slice(0, 200).map(function (p) {
          if (Array.isArray(p)) return { x: Number(p[0]), y: Number(p[1]) };
          return { x: Number(p && p.x), y: Number(p && p.y) };
        }).filter(function (p) { return isFinite(p.x) && isFinite(p.y); });
        if (pts.length) {
          var d2 = pts.map(function (p, idx) { return (idx === 0 ? 'M' : 'L') + mapX(p.x).toFixed(2) + ' ' + mapY(p.y).toFixed(2); }).join(' ');
          if (pts.length > 1) clipped.appendChild(svgMake('path', { d: d2, class: 'pt-curve pt-curve-' + (cidx % 3) }));
          pts.forEach(function (p) { clipped.appendChild(svgMake('circle', { cx: mapX(p.x).toFixed(2), cy: mapY(p.y).toFixed(2), r: 3, class: 'pt-point pt-point-' + (cidx % 3) })); });
        }
        sampled.push({ kind: 'points', points: pts, label: label });
      }
    });
    var extraPoints = Array.isArray(block.points) ? block.points.slice(0, 30) : [];
    extraPoints.forEach(function (p, pidx) {
      var pxv = Number(p && p.x), pyv = Number(p && p.y);
      if (!isFinite(pxv) || !isFinite(pyv)) return;
      clipped.appendChild(svgMake('circle', { cx: mapX(pxv).toFixed(2), cy: mapY(pyv).toFixed(2), r: 4.5, class: 'pt-point pt-point-' + (pidx % 3) }));
      if (p && p.label) {
        var lbl = String(p.label).slice(0, 60);
        clipped.appendChild(svgMake('text', { x: mapX(pxv).toFixed(2), y: (mapY(pyv) - 8).toFixed(2), 'text-anchor': 'middle', class: 'pt-point-label' }, lbl));
        legend.push({ kind: 'point', cls: 'pt-swatch-point', label: lbl });
      }
    });
    var table = make('table');
    var thead = make('thead'); var hr = make('tr');
    if (sampled.some(function (s) { return s.kind === 'expr'; })) {
      hr.appendChild(make('th', '', 'x'));
      sampled.forEach(function (s) { hr.appendChild(make('th', '', s.label)); });
      thead.appendChild(hr); table.appendChild(thead);
      var tbody = make('tbody');
      for (var ti = 0; ti < 9; ti++) {
        var tx = xr[0] + (xr[1] - xr[0]) * ti / 8;
        var tr = make('tr'); tr.appendChild(make('td', '', fmtNum(tx)));
        sampled.forEach(function (s) {
          if (s.kind === 'expr' && s.fn) {
            var ty = s.fn(tx); tr.appendChild(make('td', '', (typeof ty === 'number' && isFinite(ty)) ? fmtNum(ty) : '-'));
          } else tr.appendChild(make('td', '', '-'));
        });
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
    } else {
      hr.appendChild(make('th', '', 'x')); hr.appendChild(make('th', '', 'y'));
      thead.appendChild(hr); table.appendChild(thead);
      var tbody2 = make('tbody');
      var rows = [];
      sampled.forEach(function (s) {
        if (s.kind === 'points') s.points.slice(0, 20).forEach(function (p) { rows.push([p.x, p.y]); });
      });
      extraPoints.forEach(function (p) { if (p && isFinite(Number(p.x)) && isFinite(Number(p.y))) rows.push([Number(p.x), Number(p.y)]); });
      rows.slice(0, 40).forEach(function (r) {
        var tr2 = make('tr'); tr2.appendChild(make('td', '', fmtNum(r[0]))); tr2.appendChild(make('td', '', fmtNum(r[1]))); tbody2.appendChild(tr2);
      });
      table.appendChild(tbody2);
    }
    tableDetails.appendChild(table);
    return { svg: svg, table: tableDetails, legend: legend };
  }
  function buildGraphCard(block, opts, idx) {
    var card = make('div', 'lb-card pt-graph-card lb-graph-card');
    card.appendChild(pgHead('Graph', block.title || ''));
    var built = buildGraphSvg(block, idx);
    var wrap = make('div', 'pt-graph-svg-wrap');
    wrap.appendChild(built.svg);
    card.appendChild(wrap);
    if (built.legend && built.legend.length) {
      var leg = make('div', 'pt-graph-legend');
      leg.setAttribute('role', 'list');
      built.legend.forEach(function (item) {
        var row = make('span', 'pt-legend-item');
        row.setAttribute('role', 'listitem');
        row.appendChild(make('span', 'pt-swatch ' + item.cls));
        row.appendChild(make('span', '', item.label));
        leg.appendChild(row);
      });
      card.appendChild(leg);
    }
    card.appendChild(built.table);
    card.dataset.blockIndex = String(idx);
    card.dataset.blockType = 'graph';
    return card;
  }

  function blockContext(opts, idx) {
    opts = opts || {};
    var midRaw = opts.messageId;
    var mid = (midRaw !== undefined && midRaw !== null && midRaw !== '' && isFinite(Number(midRaw))) ? Number(midRaw) : null;
    var sid = opts.sessionId || '';
    return { mid: mid, sid: sid, bidx: idx, canSave: mid !== null && !!sid };
  }
  function savedState(opts, idx) {
    var ps = (opts && opts.practiceStates) || {};
    var s = ps[String(idx)];
    return (s && typeof s === 'object' && !Array.isArray(s)) ? s : null;
  }
  function postPractice(ctx, payload) {
    var body = { session_id: ctx.sid, message_id: ctx.mid, block_index: ctx.bidx };
    Object.keys(payload || {}).forEach(function (k) { body[k] = payload[k]; });
    return apiRequest('/api/practice_block', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin', body: JSON.stringify(body)
    });
  }
  function renderResultTable(container, columns, rows, caption, truncated) {
    container.textContent = '';
    if (!Array.isArray(columns) || !columns.length) return;
    var wrap = make('div', 'pt-result-wrap');
    var table = make('table', 'pt-result-table');
    var cap = make('caption', '', caption || 'Query result');
    table.appendChild(cap);
    var thead = make('thead'); var hr = make('tr');
    columns.forEach(function (c) { hr.appendChild(make('th', '', String(c))); });
    thead.appendChild(hr); table.appendChild(thead);
    var tbody = make('tbody');
    (Array.isArray(rows) ? rows : []).slice(0, 200).forEach(function (row) {
      var tr = make('tr');
      (Array.isArray(row) ? row : []).forEach(function (cell) {
        var td = make('td');
        if (cell === null || cell === undefined) td.appendChild(make('span', 'pt-null', 'NULL'));
        else td.textContent = String(cell);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody); wrap.appendChild(table); container.appendChild(wrap);
    if (truncated) container.appendChild(make('p', 'pt-sql-meta', 'Showing the first rows only.'));
  }

  function buildSqlCard(block, opts, idx) {
    var ctx = blockContext(opts, idx);
    var saved = savedState(opts, idx);
    var card = make('div', 'lb-card lb-practice pt-sql-card');
    card.appendChild(pgHead('SQL block', block.title || ''));
    card.appendChild(make('p', 'pr-prompt', block.prompt || 'Write a SQL query for this task.'));
    card.appendChild(make('p', 'pt-sql-meta', 'Dataset: ' + String(block.dataset || 'school')));
    var hintEl = null;
    if (block.hint) {
      hintEl = make('p', 'pr-hint-line', 'Hint: ' + String(block.hint));
      hintEl.hidden = true;
    }
    var ta = document.createElement('textarea');
    ta.className = 'pt-sql-input pr-textarea';
    ta.spellcheck = false;
    ta.setAttribute('aria-label', 'SQL query');
    ta.placeholder = 'SELECT ...';
    ta.value = (saved && typeof saved.response === 'string') ? saved.response : String(block.starter || '');
    card.appendChild(ta);
    if (hintEl) card.appendChild(hintEl);
    var actions = make('div', 'pt-sql-actions');
    var checkBtn = makeButton('Check query', 'pg-btn is-sm is-primary pt-sql-check', function () { check(); }, null, 'Check SQL query');
    actions.appendChild(checkBtn);
    if (hintEl) {
      actions.appendChild(makeButton('Show hint', 'pg-btn is-sm', function (ev) {
        hintEl.hidden = !hintEl.hidden;
        var sp = ev.currentTarget.querySelector('span');
        if (sp) sp.textContent = hintEl.hidden ? 'Show hint' : 'Hide hint';
      }, null, 'Show or hide SQL hint'));
    }
    card.appendChild(actions);
    var statusEl = make('p', 'pt-status'); statusEl.setAttribute('role', 'status'); statusEl.setAttribute('aria-live', 'polite');
    var resultEl = make('div', 'pt-sql-result');
    var explEl = make('p', 'pr-explanation', block.explanation || ''); explEl.hidden = true;
    card.append(statusEl, resultEl, explEl);
    var busy = false;
    function setStatus(text, cls) { statusEl.textContent = text || ''; statusEl.className = 'pt-status' + (cls ? ' ' + cls : ''); }
    function applyResult(result, explanation, lockOnCorrect) {
      result = result || {};
      if (Array.isArray(result.columns) && result.columns.length) {
        renderResultTable(resultEl, result.columns, result.rows || [], result.truncated ? 'Query result (truncated)' : 'Query result', !!result.truncated);
      }
      if (result.correct) {
        setStatus('Correct. Your query matches.', 'is-correct');
        if (lockOnCorrect) { ta.disabled = true; checkBtn.disabled = true; }
        if (explanation || block.explanation) { explEl.textContent = explanation || block.explanation; explEl.hidden = false; }
      } else {
        setStatus(String(result.reason || 'Not quite. Check your query and try again.'), 'is-wrong');
        explEl.hidden = true;
      }
    }
    if (saved && saved.checked) {
      if (typeof saved.response === 'string') ta.value = saved.response;
      applyResult({ correct: !!saved.correct, reason: saved.reason, columns: saved.columns, rows: saved.rows, truncated: !!saved.truncated }, saved.correct ? (block.explanation || '') : '', !!saved.correct);
    }
    async function check() {
      if (busy || ta.disabled) return;
      var sql = String(ta.value || '').trim();
      if (!sql) { setStatus('Write a SQL query first.', 'is-error'); try { ta.focus(); } catch (e) {} return; }
      if (!ctx.canSave) { setStatus('Open this block in a chat to check your query.', 'is-error'); return; }
      busy = true; checkBtn.disabled = true;
      var oldLabel = (checkBtn.querySelector('span') || checkBtn).textContent;
      setButtonLabel(checkBtn, 'Checking...');
      var res = await postPractice(ctx, { response: sql });
      busy = false; checkBtn.disabled = false; setButtonLabel(checkBtn, oldLabel);
      if (!res.ok) { setStatus(apiError(res, 'Could not check that query. Try again.'), 'is-error'); return; }
      var d = res.data || {};
      applyResult(d.result || {}, d.explanation || '', true);
      if (d.state && opts && opts.practiceStates) opts.practiceStates[String(idx)] = d.state;
    }
    ta.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); check(); }
    });
    card.dataset.blockIndex = String(idx);
    card.dataset.blockType = 'sql';
    return card;
  }

  function enhanceWorkedCard(card, block, opts, idx) {
    if (!card || !block || !Array.isArray(block.steps)) return;
    if (card.querySelector('.pt-worked-steps')) return;
    var checks = [];
    block.steps.forEach(function (step, i) {
      if (step && typeof step === 'object' && step.check && typeof step.check === 'object') checks.push({ step: step, index: i });
    });
    if (!checks.length) return;
    var ctx = blockContext(opts, idx);
    var saved = savedState(opts, idx);
    var savedSteps = saved && saved.steps && typeof saved.steps === 'object' ? saved.steps : {};
    var section = make('div', 'pt-worked-steps');
    section.appendChild(make('div', 'pt-sql-meta', 'Step checks'));
    checks.forEach(function (entry) {
      var i = entry.index;
      var rowWrap = make('div', 'pt-step-check');
      rowWrap.appendChild(make('div', 'pt-step-title', 'Step ' + (i + 1) + ': ' + String(entry.step.title || '')));
      var row = make('div', 'pt-step-row');
      var inp = document.createElement('input');
      inp.type = 'text'; inp.className = 'pr-input pt-step-input'; inp.autocomplete = 'off'; inp.spellcheck = false;
      inp.placeholder = 'Answer for this step';
      inp.setAttribute('aria-label', 'Answer for step ' + (i + 1));
      var btn = makeButton('Check step', 'pg-btn is-sm pt-step-check-btn', function () { checkStep(); }, null, 'Check step ' + (i + 1));
      row.append(inp, btn); rowWrap.appendChild(row);
      var st = make('p', 'pt-status'); st.setAttribute('role', 'status'); st.setAttribute('aria-live', 'polite');
      rowWrap.appendChild(st);
      section.appendChild(rowWrap);
      var busy = false;
      function lock(correct, response) {
        inp.value = response || '';
        if (correct) {
          inp.classList.remove('is-wrong'); inp.classList.add('is-correct'); inp.disabled = true; btn.disabled = true;
          st.textContent = 'Correct.'; st.className = 'pt-status is-correct';
        } else {
          inp.classList.remove('is-correct'); inp.classList.add('is-wrong');
          st.textContent = response ? 'Not quite yet. Edit your answer and check again.' : '';
          st.className = 'pt-status is-wrong';
        }
      }
      var prev = savedSteps[String(i)];
      if (prev && typeof prev === 'object' && prev.checked) {
        if (prev.correct) lock(true, prev.response || '');
        else { inp.value = prev.response || ''; st.textContent = 'Not quite yet. Edit your answer and check again.'; st.className = 'pt-status is-wrong'; }
      }
      async function checkStep() {
        if (busy || inp.disabled) return;
        var val = String(inp.value || '').trim();
        if (!val) { st.textContent = 'Enter an answer for this step first.'; st.className = 'pt-status is-error'; return; }
        if (!ctx.canSave) { st.textContent = 'Open this block in a chat to check this step.'; st.className = 'pt-status is-error'; return; }
        busy = true; btn.disabled = true; var old = (btn.querySelector('span') || btn).textContent; setButtonLabel(btn, 'Checking...');
        var res = await postPractice(ctx, { step_index: i, response: val });
        busy = false; btn.disabled = false; setButtonLabel(btn, old);
        if (!res.ok) { st.textContent = apiError(res, 'Could not check that step. Try again.'); st.className = 'pt-status is-error'; return; }
        var d = res.data || {};
        var result = d.result || {};
        inp.classList.remove('is-wrong', 'is-correct');
        if (result.correct) {
          inp.classList.add('is-correct'); inp.disabled = true; btn.disabled = true;
          st.textContent = 'Correct.'; st.className = 'pt-status is-correct';
        } else {
          inp.classList.add('is-wrong'); st.textContent = String(result.reason || 'Not quite. Check this step and try again.'); st.className = 'pt-status is-wrong';
        }
        if (d.state && opts && opts.practiceStates) opts.practiceStates[String(idx)] = d.state;
      }
      inp.addEventListener('keydown', function (ev) { if (ev.key === 'Enter') { ev.preventDefault(); checkStep(); } });
    });
    var promptEl = card.querySelector('.pr-prompt');
    if (promptEl && promptEl.parentNode === card) card.insertBefore(section, promptEl.nextSibling);
    else card.insertBefore(section, card.firstChild ? card.firstChild.nextSibling : null);
  }

  function installBuildStudyBlocks() {
    var orig = window.buildStudyBlocks;
    if (window.__zivoPracticeBlocksWrapped) return;
    window.__zivoPracticeBlocksWrapped = true;
    window.buildStudyBlocks = function (blocks, opts) {
      try {
        opts = opts || {};
        if (!Array.isArray(blocks) || !blocks.length) return null;
        var startIndex = (typeof opts.startIndex === 'number' && isFinite(opts.startIndex) && opts.startIndex >= 0) ? Math.floor(opts.startIndex) : 0;
        var wrap = make('div', 'study-blocks');
        var count = 0;
        blocks.forEach(function (block, idx) {
          if (count >= 3) return;
          if (!block || typeof block !== 'object') return;
          var type = String(block.type || '').toLowerCase();
          var realIdx = startIndex + idx;
          var el = null;
          if (type === 'graph') {
            try { el = buildGraphCard(block, opts, realIdx); } catch (e) { el = null; }
          } else if (type === 'sql') {
            try { el = buildSqlCard(block, opts, realIdx); } catch (e) { el = null; }
          } else if (typeof orig === 'function') {
            try {
              var padded = [];
              for (var k = 0; k < realIdx; k++) padded.push(null);
              padded.push(block);
              var built = orig.call(window, padded, opts);
              if (built && built.firstElementChild) el = built.firstElementChild;
            } catch (e2) { el = null; }
            if (el && type === 'worked') { try { enhanceWorkedCard(el, block, opts, realIdx); } catch (e3) {} }
          }
          if (el) {
            if (!el.dataset.blockIndex) el.dataset.blockIndex = String(realIdx);
            if (!el.dataset.blockType) el.dataset.blockType = type;
            wrap.appendChild(el); count++;
          }
        });
        return count ? wrap : null;
      } catch (e) {
        try { return typeof orig === 'function' ? orig.apply(window, arguments) : null; } catch (e2) { return null; }
      }
    };
  }

  /* ── Practice page: SQL lab tab, import card, worksheet button ─────── */
  function practiceTabState() {
    try { if (typeof practiceState !== 'undefined' && practiceState) return practiceState; } catch (e) {}
    return null;
  }
  function markTabActive(tabs, activeId) {
    if (!tabs) return;
    Array.prototype.forEach.call(tabs.querySelectorAll('.pr-tab'), function (b) {
      var on = b.id === activeId;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    });
  }
  function ensureSqlTab(tabs) {
    var tab = byId('prTab-sqllab');
    if (tab) return tab;
    tab = make('button', 'pr-tab');
    tab.type = 'button'; tab.id = 'prTab-sqllab'; tab.dataset.prTab = 'sqllab';
    tab.setAttribute('role', 'tab'); tab.setAttribute('aria-controls', 'prBody'); tab.setAttribute('aria-selected', 'false'); tab.tabIndex = -1;
    tab.appendChild(document.createTextNode('SQL lab'));
    tab.addEventListener('click', function (ev) {
      ev.preventDefault(); ev.stopPropagation();
      PT.sqlActive = true;
      markTabActive(tabs, 'prTab-sqllab');
      var body = byId('prBody');
      if (body) {
        body.setAttribute('aria-labelledby', 'prTab-sqllab');
        body.textContent = '';
        renderSqlLabPanel(body);
      }
    });
    tabs.appendChild(tab);
    return tab;
  }
  function renderSqlLabPanel(body) {
    var panel = make('div', 'pt-sql-lab');
    var layout = make('div', 'pt-lab-grid');
    var left = make('div', 'pr-stack');
    var right = make('div', 'pr-stack');
    var c1 = make('section', 'pg-card');
    c1.appendChild(make('h2', 'pg-card-title', 'SQL lab'));
    c1.appendChild(make('p', 'pg-card-sub', 'Practise read-only SELECT queries on bundled sample datasets. Each run uses a fresh in-memory copy.'));
    var dsField = make('label', 'pr-field');
    dsField.appendChild(make('span', '', 'Dataset'));
    var sel = document.createElement('select'); sel.className = 'pr-select'; sel.id = 'ptSqlLabDataset'; sel.setAttribute('aria-label', 'SQL dataset');
    var datasets = Array.isArray(PT.sqlLab.datasets) ? PT.sqlLab.datasets : [];
    if (!datasets.length) {
      var opt = document.createElement('option'); opt.value = PT.sqlLab.dataset || 'school'; opt.textContent = 'Loading...'; sel.appendChild(opt);
    } else {
      datasets.forEach(function (ds) {
        var o = document.createElement('option'); o.value = ds.name; o.textContent = (ds.title || ds.name) + ' (' + ds.name + ')';
        if (ds.name === PT.sqlLab.dataset) o.selected = true;
        sel.appendChild(o);
      });
    }
    dsField.appendChild(sel); c1.appendChild(dsField);
    var schemaBox = make('pre', 'pt-lab-schema', 'Loading dataset schema...');
    var schemaDetails = make('details', 'pt-graph-table');
    schemaDetails.open = true;
    schemaDetails.appendChild(make('summary', '', 'Schema and sample rows'));
    schemaDetails.appendChild(schemaBox);
    c1.appendChild(schemaDetails);
    left.appendChild(c1);
    var c2 = make('section', 'pg-card');
    c2.appendChild(make('h2', 'pg-card-title', 'Run a query'));
    c2.appendChild(make('p', 'pg-card-sub', 'Only SELECT statements are allowed. Press Ctrl or Cmd and Enter to run.'));
    var ta = document.createElement('textarea');
    ta.id = 'ptSqlLabInput'; ta.className = 'pt-sql-input'; ta.spellcheck = false;
    ta.setAttribute('aria-label', 'SQL lab query');
    ta.placeholder = 'SELECT name, grade FROM students ORDER BY grade DESC;';
    ta.value = PT.sqlLab.query || '';
    var actions = make('div', 'pt-sql-lab-actions');
    var runBtn = makeButton(PT.sqlLab.loading ? 'Running...' : 'Run query', 'pg-btn is-sm is-primary', function () { runSqlLab(); }, 'ptSqlLabRun', 'Run SQL query');
    runBtn.disabled = !!PT.sqlLab.loading;
    var resetBtn = makeButton('Reset', 'pg-btn is-sm', function () {
      PT.sqlLab.query = ''; ta.value = ''; PT.sqlLab.result = null; PT.sqlLab.error = ''; renderSqlLabPanel(body);
      try { var again = byId('ptSqlLabInput'); if (again) again.focus(); } catch (e) {}
    }, 'ptSqlLabReset', 'Reset SQL lab');
    actions.append(runBtn, resetBtn);
    var statusEl = make('p', 'pt-status'); statusEl.id = 'ptSqlLabStatus'; statusEl.setAttribute('role', 'status'); statusEl.setAttribute('aria-live', 'polite');
    if (PT.sqlLab.error) { statusEl.textContent = PT.sqlLab.error; statusEl.className = 'pt-status is-error'; }
    var resultEl = make('div', 'pt-sql-result');
    if (PT.sqlLab.result) {
      renderResultTable(resultEl, PT.sqlLab.result.columns || [], PT.sqlLab.result.rows || [], PT.sqlLab.result.truncated ? 'Query result (truncated)' : 'Query result', !!PT.sqlLab.result.truncated);
      if (!PT.sqlLab.error) { statusEl.textContent = (PT.sqlLab.result.row_count || (PT.sqlLab.result.rows || []).length) + ' row(s) returned.'; statusEl.className = 'pt-status is-correct'; }
    }
    c2.append(ta, actions, statusEl, resultEl);
    right.appendChild(c2);
    layout.append(left, right);
    panel.appendChild(layout);
    body.appendChild(panel);
    function updateSchema() {
      var list = Array.isArray(PT.sqlLab.datasets) ? PT.sqlLab.datasets : [];
      var found = null;
      for (var i = 0; i < list.length; i++) { if (list[i].name === PT.sqlLab.dataset) { found = list[i]; break; } }
      schemaBox.textContent = found ? (found.sql || '') : 'Schema unavailable.';
    }
    function loadDatasets() {
      if (Array.isArray(PT.sqlLab.datasets) && PT.sqlLab.datasets.length) { updateSchema(); return; }
      apiRequest('/api/sql/datasets').then(function (res) {
        if (!res.ok || !res.data || !Array.isArray(res.data.datasets)) {
          schemaBox.textContent = 'Could not load SQL datasets.';
          statusEl.textContent = apiError(res, 'Could not load SQL datasets.'); statusEl.className = 'pt-status is-error';
          return;
        }
        PT.sqlLab.datasets = res.data.datasets;
        var names = PT.sqlLab.datasets.map(function (d) { return d.name; });
        if (names.indexOf(PT.sqlLab.dataset) < 0) PT.sqlLab.dataset = names[0] || 'school';
        sel.textContent = '';
        PT.sqlLab.datasets.forEach(function (ds) {
          var o = document.createElement('option'); o.value = ds.name; o.textContent = (ds.title || ds.name) + ' (' + ds.name + ')';
          if (ds.name === PT.sqlLab.dataset) o.selected = true;
          sel.appendChild(o);
        });
        updateSchema();
      });
    }
    sel.addEventListener('change', function () { PT.sqlLab.dataset = sel.value; updateSchema(); });
    ta.addEventListener('input', function () { PT.sqlLab.query = ta.value; });
    ta.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); runSqlLab(); }
    });
    async function runSqlLab() {
      if (PT.sqlLab.loading) return;
      var sql = String(ta.value || '').trim();
      PT.sqlLab.query = ta.value;
      if (!sql) { PT.sqlLab.error = 'Write a SQL query first.'; statusEl.textContent = PT.sqlLab.error; statusEl.className = 'pt-status is-error'; try { ta.focus(); } catch (e) {} return; }
      PT.sqlLab.loading = true; PT.sqlLab.error = ''; runBtn.disabled = true; setButtonLabel(runBtn, 'Running...');
      statusEl.textContent = 'Running query...'; statusEl.className = 'pt-status';
      var res = await apiRequest('/api/sql/run', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
        body: JSON.stringify({ dataset: PT.sqlLab.dataset, sql: sql, max_rows: 100 })
      });
      PT.sqlLab.loading = false; runBtn.disabled = false; setButtonLabel(runBtn, 'Run query');
      if (!res.ok) {
        PT.sqlLab.error = apiError(res, 'Could not run that query.');
        PT.sqlLab.result = null;
        statusEl.textContent = PT.sqlLab.error; statusEl.className = 'pt-status is-error';
        resultEl.textContent = '';
        return;
      }
      PT.sqlLab.error = '';
      PT.sqlLab.result = res.data || {};
      var rows = Array.isArray(PT.sqlLab.result.rows) ? PT.sqlLab.result.rows : [];
      renderResultTable(resultEl, PT.sqlLab.result.columns || [], rows, PT.sqlLab.result.truncated ? 'Query result (truncated)' : 'Query result', !!PT.sqlLab.result.truncated);
      statusEl.textContent = rows.length + ' row(s) returned.' + (PT.sqlLab.result.truncated ? ' Showing the first ' + rows.length + '.' : '');
      statusEl.className = 'pt-status is-correct';
    }
    updateSchema();
    loadDatasets();
  }

  function buildImportCard() {
    var card = make('section', 'pg-card pt-import-card');
    card.id = 'ptImportCard';
    card.appendChild(make('h2', 'pg-card-title', 'Import Anki or TSV'));
    card.appendChild(make('p', 'pg-card-sub', 'Bring Basic cards from a legacy .apkg deck or a tab or comma separated file into your question bank and review queue. Files up to 20 MB.'));
    var fileField = make('label', 'pt-field');
    fileField.appendChild(make('span', '', 'File (.apkg, .tsv or .csv)'));
    var fileInp = document.createElement('input');
    fileInp.type = 'file'; fileInp.id = 'ptAnkiFile'; fileInp.accept = '.apkg,.tsv,.csv,.txt,application/octet-stream,text/tab-separated-values,text/csv,text/plain';
    fileField.appendChild(fileInp); card.appendChild(fileField);
    var modeField = make('label', 'pt-field');
    modeField.appendChild(make('span', '', 'Import into'));
    var modeSel = document.createElement('select'); modeSel.id = 'ptAnkiMode';
    [['both', 'Question bank and review queue'], ['bank', 'Question bank only'], ['review', 'Review queue only']].forEach(function (o) {
      var opt = document.createElement('option'); opt.value = o[0]; opt.textContent = o[1]; modeSel.appendChild(opt);
    });
    modeField.appendChild(modeSel); card.appendChild(modeField);
    var topicField = make('label', 'pt-field');
    topicField.appendChild(make('span', '', 'Topic override (optional)'));
    var topicInp = document.createElement('input'); topicInp.type = 'text'; topicInp.id = 'ptAnkiTopic'; topicInp.maxLength = 80; topicInp.placeholder = 'Defaults to the deck name or row topic';
    topicField.appendChild(topicInp); card.appendChild(topicField);
    var actions = make('div', 'pr-actions');
    var importBtn = makeButton('Import cards', 'pg-btn is-sm is-primary', function () { doImport(); }, 'ptAnkiImportBtn');
    actions.appendChild(importBtn); card.appendChild(actions);
    var statusEl = make('p', 'pr-status pt-status'); statusEl.id = 'ptAnkiStatus'; statusEl.setAttribute('role', 'status'); statusEl.setAttribute('aria-live', 'polite'); statusEl.hidden = true;
    card.appendChild(statusEl);
    var previewEl = make('div', 'pt-import-previews'); card.appendChild(previewEl);
    async function doImport() {
      var file = fileInp.files && fileInp.files[0];
      previewEl.textContent = '';
      statusEl.hidden = false;
      if (!file) { statusEl.textContent = 'Choose an Anki .apkg or TSV file first.'; statusEl.className = 'pr-status pt-status is-error'; return; }
      if (file.size > 20 * 1024 * 1024) { statusEl.textContent = 'That file is too large. The import limit is 20 MB.'; statusEl.className = 'pr-status pt-status is-error'; return; }
      importBtn.disabled = true; setButtonLabel(importBtn, 'Importing...');
      statusEl.textContent = 'Importing ' + String(file.name || 'file') + '...'; statusEl.className = 'pr-status pt-status';
      var qs = 'filename=' + encodeURIComponent(String(file.name || 'import')) + '&mode=' + encodeURIComponent(modeSel.value || 'both');
      if (String(topicInp.value || '').trim()) qs += '&topic=' + encodeURIComponent(String(topicInp.value || '').trim());
      var ctype = /\.apkg$/i.test(String(file.name || '')) ? 'application/octet-stream' : 'text/plain';
      var res = null;
      try {
        var r = await fetch('/api/import/anki?' + qs, { method: 'POST', headers: { 'Content-Type': ctype }, body: file, credentials: 'same-origin' });
        var data = {};
        try { data = await r.json(); } catch (e) { data = {}; }
        res = { ok: !!r.ok && !(data && data.ok === false), status: r.status, data: data || {} };
      } catch (e) {
        res = { ok: false, status: 0, data: { error: 'Could not reach Zivo. Check your connection and try again.' } };
      }
      importBtn.disabled = false; setButtonLabel(importBtn, 'Import cards');
      if (!res.ok) {
        statusEl.textContent = apiError(res, 'Could not import that file.');
        statusEl.className = 'pr-status pt-status is-error';
        return;
      }
      var d = res.data || {};
      var msg = 'Imported ' + (Number(d.bank_added) || 0) + ' to the question bank (' + (Number(d.bank_duplicates) || 0) + ' duplicates) and ' + (Number(d.review_added) || 0) + ' to the review queue (' + (Number(d.review_duplicates) || 0) + ' duplicates).';
      if (Number(d.skipped)) msg += ' Skipped ' + Number(d.skipped) + '.';
      statusEl.textContent = msg;
      statusEl.className = 'pr-status pt-status is-correct';
      if (Array.isArray(d.previews) && d.previews.length) {
        var ul = make('ul', 'data-list');
        d.previews.slice(0, 5).forEach(function (p) {
          var li = make('li'); li.textContent = String(p.front || '').slice(0, 120) + ' -> ' + String(p.back || '').slice(0, 140);
          ul.appendChild(li);
        });
        previewEl.appendChild(ul);
      }
    }
    return card;
  }

  function enhancePracticePage() {
    if (PT.enhancing) return;
    if (!document.body || document.body.dataset.page !== 'practice') return;
    var host = byId('pagePractice');
    if (!host) return;
    var tabs = host.querySelector('.pr-tabs');
    if (!tabs) return;
    PT.enhancing = true;
    try {
      var sqlTab = ensureSqlTab(tabs);
      if (!tabs.dataset.ptBound) {
        tabs.dataset.ptBound = '1';
        tabs.addEventListener('click', function (ev) {
          var b = ev.target && ev.target.closest ? ev.target.closest('.pr-tab') : null;
          if (!b || b.id === 'prTab-sqllab') return;
          PT.sqlActive = false;
        }, true);
        tabs.addEventListener('keydown', function (ev) {
          if (ev.key !== 'ArrowRight' && ev.key !== 'ArrowLeft') return;
          var done = false;
          try { done = Array.prototype.some.call(tabs.querySelectorAll('.pr-tab.is-active'), function (x) { return x.id === 'prTab-sqllab'; }); } catch (e) {}
          if (done) { PT.sqlActive = false; }
        }, true);
      }
      var body = byId('prBody');
      if (!body) return;
      if (PT.sqlActive) {
        markTabActive(tabs, 'prTab-sqllab');
        if (!body.querySelector('.pt-sql-lab')) {
          body.setAttribute('aria-labelledby', 'prTab-sqllab');
          body.textContent = '';
          renderSqlLabPanel(body);
        }
        return;
      }
      if (sqlTab) {
        sqlTab.classList.remove('is-active');
        sqlTab.setAttribute('aria-selected', 'false'); sqlTab.tabIndex = -1;
      }
      var state = practiceTabState();
      var activeTab = '';
      try { activeTab = state ? String(state.tab || '') : ''; } catch (e) { activeTab = ''; }
      if (!activeTab) {
        var activeBtn = tabs.querySelector('.pr-tab.is-active');
        activeTab = activeBtn && activeBtn.dataset ? String(activeBtn.dataset.prTab || '') : '';
      }
      if (activeTab === 'bank' && !byId('ptImportCard')) {
        var card = buildImportCard();
        var layout = body.querySelector('.pr-layout');
        var stacks = layout ? layout.querySelectorAll('.pr-stack') : null;
        var target = stacks && stacks.length ? stacks[stacks.length - 1] : body;
        target.appendChild(card);
      }
      if (activeTab === 'bank' || activeTab === 'packs') {
        var headActions = host.querySelector('.page-head .page-actions');
        if (headActions && !byId('ptWorksheetBtn')) {
          headActions.appendChild(makeButton('Print worksheet', 'pg-btn', function () { openWorksheetOverlay(); }, 'ptWorksheetBtn', 'Print practice worksheet'));
        }
      }
    } finally {
      PT.enhancing = false;
    }
  }

  function installPracticePageHook() {
    if (typeof window.renderPracticePage === 'function' && !window.__zivoPracticeRenderWrapped) {
      window.__zivoPracticeRenderWrapped = true;
      var origRender = window.renderPracticePage;
      window.renderPracticePage = function () {
        var out = origRender.apply(this, arguments);
        try { enhancePracticePage(); } catch (e) {}
        return out;
      };
    }
    var page = byId('pagePractice');
    if (page && typeof MutationObserver === 'function' && !page.__ptObserved) {
      page.__ptObserved = true;
      try {
        new MutationObserver(function () {
          if (PT.enhancing || PT.enhanceTimer) return;
          PT.enhanceTimer = setTimeout(function () {
            PT.enhanceTimer = 0;
            try { enhancePracticePage(); } catch (e) {}
          }, 0);
        }).observe(page, { childList: true });
      } catch (e) {}
    }
    try { enhancePracticePage(); } catch (e) {}
  }

  /* ── Printable worksheet ───────────────────────────────────────────── */
  function worksheetItems() {
    try {
      if (typeof practiceState !== 'undefined' && practiceState && practiceState.bank && Array.isArray(practiceState.bank.items) && practiceState.bank.items.length) {
        var quizzes = practiceState.bank.items.filter(function (it) { return it && it.kind === 'quiz'; });
        var selectedKeys = Object.keys(practiceState.bank.selected || {});
        if (selectedKeys.length) {
          var chosen = quizzes.filter(function (it) { return selectedKeys.indexOf(String(it.id)) >= 0; });
          if (chosen.length) return Promise.resolve(chosen);
        }
        if (quizzes.length) return Promise.resolve(quizzes);
      }
    } catch (e) {}
    return fetch('/api/banks?limit=200', { credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) { return (Array.isArray(d.items) ? d.items : []).filter(function (it) { return it && it.kind === 'quiz'; }); })
      .catch(function () { return []; });
  }
  function shuffleArray(arr) {
    var a = arr.slice();
    for (var i = a.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var tmp = a[i]; a[i] = a[j]; a[j] = tmp;
    }
    return a;
  }
  function ensureWorksheetOverlay() {
    var ov = byId('ptWorksheetOverlay');
    if (ov) return ov;
    ov = make('div', 'pt-modal-overlay pt-print-root');
    ov.id = 'ptWorksheetOverlay'; ov.hidden = true;
    var panel = make('div', 'pt-modal-panel'); panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true'); panel.setAttribute('aria-labelledby', 'ptWorksheetTitle'); panel.tabIndex = -1;
    var head = make('div', 'pt-modal-head pt-no-print');
    var left = make('div');
    left.appendChild(make('div', 'pt-modal-kicker', 'Practice'));
    var h = make('h2', 'pt-modal-title', 'Printable worksheet'); h.id = 'ptWorksheetTitle'; left.appendChild(h);
    var closeBtn = makeButton('Close', 'pt-close-btn', function () { closeWorksheetOverlay(true); }, null, 'Close worksheet');
    head.append(left, closeBtn);
    var body = make('div', 'pt-modal-body'); body.id = 'ptWorksheetBody';
    panel.append(head, body); ov.appendChild(panel); document.body.appendChild(ov);
    installBackdropClose(ov, function () { closeWorksheetOverlay(true); });
    return ov;
  }
  function closeWorksheetOverlay(restore) {
    var ov = byId('ptWorksheetOverlay'); if (!ov) return;
    ov.hidden = true;
    if (restore) { try { if (PT.worksheetOpener && PT.worksheetOpener.focus) PT.worksheetOpener.focus(); } catch (e) {} }
    PT.worksheetOpener = null;
  }
  function openWorksheetOverlay() {
    var ov = ensureWorksheetOverlay();
    PT.worksheetOpener = document.activeElement;
    ov.hidden = false;
    var body = byId('ptWorksheetBody'); if (!body) return;
    body.textContent = '';
    body.appendChild(make('p', 'pt-status', 'Preparing worksheet...'));
    try { var panel = ov.querySelector('.pt-modal-panel'); if (panel) panel.focus(); } catch (e) {}
    worksheetItems().then(function (items) {
      PT.worksheetItems = items || [];
      renderWorksheetOverlay();
    }).catch(function () { PT.worksheetItems = []; renderWorksheetOverlay(); });
  }
  function renderWorksheetOverlay() {
    var body = byId('ptWorksheetBody'); if (!body) return;
    body.textContent = '';
    var controls = make('div', 'pt-worksheet-controls pt-no-print');
    var shuffleLabel = make('label');
    var shuffleCb = document.createElement('input'); shuffleCb.type = 'checkbox'; shuffleCb.id = 'ptWorksheetShuffle'; shuffleCb.checked = !!PT.worksheetShuffle;
    shuffleLabel.append(shuffleCb, document.createTextNode('Shuffle questions and options'));
    controls.appendChild(shuffleLabel);
    controls.appendChild(makeButton('Print worksheet', 'pg-btn is-sm is-primary', function () {
      try {
        document.body.classList.add('pt-printing');
        window.print();
        setTimeout(function () { document.body.classList.remove('pt-printing'); }, 600);
      } catch (e) { document.body.classList.remove('pt-printing'); }
    }, 'ptWorksheetPrint'));
    body.appendChild(controls);
    if (!PT.worksheetItems.length) {
      body.appendChild(make('p', 'pt-status is-error', 'No quiz questions available yet. Add questions to your bank or generate a quiz pack first.'));
      return;
    }
    var items = PT.worksheetItems.slice();
    if (shuffleCb.checked) items = shuffleArray(items);
    var prepared = items.map(function (it) {
      var opts = Array.isArray(it.options) ? it.options.map(function (o) { return String(o); }) : [];
      var answer = Number(it.answer);
      var pairs = opts.map(function (o, i) { return { text: o, correct: i === answer }; });
      if (shuffleCb.checked) pairs = shuffleArray(pairs);
      var newAnswer = 0;
      pairs.forEach(function (p, i) { if (p.correct) newAnswer = i; });
      return { prompt: String(it.prompt || it.question || 'Question'), options: pairs.map(function (p) { return p.text; }), answer: newAnswer, explanation: String(it.explanation || ''), topic: String(it.topic || '') };
    });
    var sheet = make('div', 'pt-worksheet-sheet');
    sheet.appendChild(make('h2', '', 'Practice worksheet'));
    var meta = 'Name: ____________________    Date: ______________    Questions: ' + prepared.length;
    sheet.appendChild(make('p', 'pt-worksheet-meta', meta));
    var letters = ['A', 'B', 'C', 'D'];
    prepared.forEach(function (q, idx) {
      var qWrap = make('div', 'pt-worksheet-q');
      qWrap.appendChild(make('p', 'pt-worksheet-q-text', (idx + 1) + '. ' + q.prompt));
      var ul = make('ul', 'pt-worksheet-opts');
      q.options.forEach(function (opt, oi) {
        ul.appendChild(make('li', '', (letters[oi] || String(oi + 1)) + '. ' + opt));
      });
      qWrap.appendChild(ul);
      qWrap.appendChild(make('div', 'pt-worksheet-line', ''));
      sheet.appendChild(qWrap);
    });
    var key = make('section', 'pt-worksheet-answer-key');
    key.appendChild(make('h2', '', 'Answer key'));
    var ol = document.createElement('ol');
    prepared.forEach(function (q) {
      var letter = letters[q.answer] || String(q.answer + 1);
      var text = (q.options[q.answer] !== undefined ? (letter + '. ' + q.options[q.answer]) : letter);
      if (q.explanation) text += ' - ' + q.explanation;
      ol.appendChild(make('li', '', text));
    });
    key.appendChild(ol); sheet.appendChild(key);
    body.appendChild(sheet);
    shuffleCb.addEventListener('change', function () { PT.worksheetShuffle = !!shuffleCb.checked; renderWorksheetOverlay(); });
  }
  function installWorksheetPrintHook() {
    window.addEventListener('afterprint', function () {
      try {
        if (!byId('ptWorksheetOverlay') || byId('ptWorksheetOverlay').hidden) return;
        if (PT.worksheetOpener && PT.worksheetOpener.focus) PT.worksheetOpener.focus();
      } catch (e) {}
    });
  }

  /* ── Library replay overlay ────────────────────────────────────────── */
  function enhanceLibraryGrid() {
    var grid = byId('libraryGrid'); if (!grid) return;
    var cards = Array.prototype.slice.call(grid.querySelectorAll('.lib-card'));
    if (!cards.length) return;
    var filtered = [];
    try {
      if (typeof libraryData !== 'undefined' && libraryData && Array.isArray(libraryData.items)) {
        var q = (typeof libraryQuery !== 'undefined' ? String(libraryQuery || '') : '').trim().toLowerCase();
        var filter = (typeof libraryFilter !== 'undefined' ? String(libraryFilter || 'all') : 'all');
        filtered = libraryData.items.filter(function (it) {
          if (filter !== 'all' && it.type !== filter) return false;
          if (!q) return true;
          return (String(it.title || '') + ' ' + String(it.preview || '') + ' ' + String(it.meta || '') + ' ' + String(it.label || '') + ' ' + String(it.session_title || '')).toLowerCase().indexOf(q) >= 0;
        });
      }
    } catch (e) { filtered = []; }
    cards.forEach(function (card, i) {
      var item = filtered[i];
      if (!item) return;
      card.dataset.ptLibId = String(item.id || '');
      card.dataset.ptLibType = String(item.type || '');
      if (ALLOWED_REPLAY.indexOf(item.type) < 0) return;
      if (card.querySelector('.pt-lib-practice')) return;
      var foot = card.querySelector('.lib-foot');
      if (!foot) return;
      var btn = makeButton('Practice', 'pg-btn is-sm is-primary pt-lib-practice', function () { openLibraryReplay(item); }, null, 'Practice ' + String(item.title || item.type || 'study item'));
      foot.appendChild(btn);
    });
  }
  function installLibraryHook() {
    if (typeof window.renderLibraryItems === 'function' && !window.__zivoLibraryItemsWrapped) {
      window.__zivoLibraryItemsWrapped = true;
      var origItems = window.renderLibraryItems;
      window.renderLibraryItems = function () {
        var out = origItems.apply(this, arguments);
        try { enhanceLibraryGrid(); } catch (e) {}
        return out;
      };
    }
    var page = byId('pageLibrary');
    if (page && typeof MutationObserver === 'function' && !page.__ptLibObserved) {
      page.__ptLibObserved = true;
      try {
        var timer = 0;
        new MutationObserver(function () {
          if (timer) return;
          timer = setTimeout(function () { timer = 0; try { enhanceLibraryGrid(); } catch (e) {} }, 0);
        }).observe(page, { childList: true, subtree: true });
      } catch (e) {}
    }
    try { enhanceLibraryGrid(); } catch (e) {}
  }
  function ensureReplayOverlay() {
    var ov = byId('libReplayOverlay');
    if (ov) return ov;
    ov = make('div', 'pt-modal-overlay');
    ov.id = 'libReplayOverlay'; ov.hidden = true;
    var panel = make('div', 'pt-modal-panel'); panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true'); panel.setAttribute('aria-labelledby', 'libReplayTitle'); panel.tabIndex = -1;
    var head = make('div', 'pt-modal-head');
    var left = make('div');
    left.appendChild(make('div', 'pt-modal-kicker', 'Library practice'));
    var h = make('h2', 'pt-modal-title', 'Practice'); h.id = 'libReplayTitle'; left.appendChild(h);
    var closeBtn = makeButton('Close', 'pt-close-btn', function () { closeLibraryReplay(true); }, 'libReplayClose', 'Close practice replay');
    head.append(left, closeBtn);
    var body = make('div', 'pt-modal-body'); body.id = 'libReplayBody';
    panel.append(head, body); ov.appendChild(panel); document.body.appendChild(ov);
    installBackdropClose(ov, function () { closeLibraryReplay(true); });
    return ov;
  }
  function closeLibraryReplay(restore) {
    var ov = byId('libReplayOverlay'); if (!ov) return;
    ov.hidden = true;
    if (restore) { try { if (PT.replayOpener && PT.replayOpener.focus) PT.replayOpener.focus(); } catch (e) {} }
    PT.replayOpener = null;
  }
  function openLibraryReplay(item) {
    var ov = ensureReplayOverlay();
    var body = byId('libReplayBody'); if (!body) return;
    PT.replayOpener = document.activeElement;
    body.textContent = '';
    body.appendChild(make('p', 'pt-status', 'Loading practice item...'));
    var title = ov.querySelector('.pt-modal-title');
    if (title) title.textContent = String(item.title || item.label || 'Practice');
    ov.hidden = false;
    try { var panel = ov.querySelector('.pt-modal-panel'); if (panel) panel.focus(); } catch (e) {}
    apiRequest('/api/library/block?id=' + encodeURIComponent(String(item.id || '')), { credentials: 'same-origin' }).then(function (res) {
      if (ov.hidden) return;
      body.textContent = '';
      if (!res.ok || !res.data || !res.data.ok) {
        body.appendChild(make('p', 'pt-status is-error', apiError(res, 'Could not open that practice item.')));
        return;
      }
      var data = res.data || {};
      if (title) title.textContent = String(item.title || item.label || data.type || 'Practice');
      if (data.type === 'quiz' && data.quiz) { renderQuizReplay(data, body); return; }
      var block = data.block;
      if (!block || typeof block !== 'object') { body.appendChild(make('p', 'pt-status is-error', 'This practice item is not available.')); return; }
      var bidx = (typeof data.block_index === 'number' && isFinite(data.block_index)) ? data.block_index : 0;
      var ps = (data.practice_states && typeof data.practice_states === 'object') ? data.practice_states : {};
      if (data.state && typeof data.state === 'object') ps[String(bidx)] = data.state;
      var cr = (data.code_reviews && typeof data.code_reviews === 'object') ? data.code_reviews : {};
      if (data.code_review && typeof data.code_review === 'object') cr[String(bidx)] = data.code_review;
      if (typeof window.buildStudyBlocks !== 'function') { body.appendChild(make('p', 'pt-status is-error', 'Practice renderer unavailable.')); return; }
      var built = window.buildStudyBlocks([block], {
        messageId: data.message_id, sessionId: data.session_id, blockIndex: bidx, startIndex: bidx,
        practiceStates: ps, codeReviews: cr, reviewItems: []
      });
      if (built) body.appendChild(built);
      else {
        var msg = data.type === 'sql' ? 'Could not render this SQL block.' : 'Could not render this practice block.';
        body.appendChild(make('p', 'pt-status is-error', msg));
      }
    }).catch(function () {
      if (ov.hidden) return;
      body.textContent = '';
      body.appendChild(make('p', 'pt-status is-error', 'Could not open that practice item.'));
    });
  }
  function renderQuizReplay(data, body) {
    var quiz = data.quiz || {};
    var wrap = make('div', 'lb-card lb-practice pt-quiz-replay');
    wrap.appendChild(pgHead('Quick check', String(quiz.question || '').slice(0, 90)));
    wrap.appendChild(make('p', 'pr-prompt', String(quiz.question || '')));
    var options = Array.isArray(quiz.options) ? quiz.options.slice(0, 4) : [];
    var letters = ['A', 'B', 'C', 'D'];
    var answer = Number(quiz.answer);
    var optsWrap = make('div', 'pr-stack');
    var statusEl = make('p', 'pt-status'); statusEl.setAttribute('role', 'status'); statusEl.setAttribute('aria-live', 'polite');
    var explEl = make('p', 'pr-explanation', String(quiz.explanation || '')); explEl.hidden = true;
    var buttons = [];
    options.forEach(function (opt, i) {
      var b = makeButton((letters[i] || String(i + 1)) + '. ' + String(opt), 'pg-btn is-sm pt-quiz-opt', function () {
        buttons.forEach(function (x, xi) { x.disabled = true; x.classList.remove('is-correct', 'is-wrong'); if (xi === answer) x.classList.add('is-correct'); });
        if (i !== answer) b.classList.add('is-wrong');
        var ok = i === answer;
        statusEl.textContent = ok ? 'Correct.' : 'Not quite. The correct answer is ' + (letters[answer] || String(answer + 1)) + '.';
        statusEl.className = 'pt-status ' + (ok ? 'is-correct' : 'is-wrong');
        if (quiz.explanation) { explEl.textContent = String(quiz.explanation); explEl.hidden = false; }
      });
      b.style.textAlign = 'left';
      buttons.push(b); optsWrap.appendChild(b);
    });
    wrap.append(optsWrap, statusEl, explEl);
    if (data.quiz_answer !== null && data.quiz_answer !== undefined && Number(data.quiz_answer) >= 0 && Number(data.quiz_answer) <= 3) {
      statusEl.textContent = 'Last answered: ' + (letters[Number(data.quiz_answer)] || String(Number(data.quiz_answer) + 1)) + '.';
      statusEl.className = 'pt-status';
    }
    body.appendChild(wrap);
  }

  function init() {
    try { injectStyles(); } catch (e) {}
    try { installBuildStudyBlocks(); } catch (e) {}
    try { installPracticePageHook(); } catch (e) {}
    try { installLibraryHook(); } catch (e) {}
    try { installWorksheetPrintHook(); } catch (e) {}
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { try { init(); } catch (e) {} });
  else init();
  window.ZivoPracticeTools = {
    openLibraryReplay: openLibraryReplay,
    openWorksheet: openWorksheetOverlay,
    parseGraphExpr: parseGraphExpr,
    buildGraphSvg: function (block) { return buildGraphSvg(block || {}, 0); },
    refreshPractice: function () { try { enhancePracticePage(); } catch (e) {} }
  };
})();
