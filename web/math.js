/* ZivoMath: local KaTeX rendering for inline $...$ and display $$...$$ / \[...\] / \(...\) math.
 *
 * - Vendor KaTeX lives in /vendor/katex (no network, no CDN).
 * - Text is tokenized on text nodes only, so HTML is never injected from model text.
 * - Code, inputs, SVG, existing KaTeX output and nodes marked data-no-math are skipped.
 * - When KaTeX is unavailable or a formula fails, readable Unicode text is shown instead
 *   of raw TeX delimiters or error commands.
 */
(function () {
  'use strict';
  if (window.ZivoMath && window.ZivoMath.version) return;

  var cache = new Map();
  var MAX_CACHE = 800;
  var SKIP_SELECTOR = 'code, pre, kbd, samp, script, style, textarea, input, select, svg, math, .katex, .zivo-math, .zivo-math-fallback, .no-math, [data-no-math], .cmdk-input, .set-input';

  var GREEK = {
    alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', epsilon: 'ε', varepsilon: 'ε', zeta: 'ζ',
    eta: 'η', theta: 'θ', vartheta: 'ϑ', iota: 'ι', kappa: 'κ', lambda: 'λ', mu: 'μ', nu: 'ν',
    xi: 'ξ', omicron: 'ο', pi: 'π', varpi: 'ϖ', rho: 'ρ', varrho: 'ϱ', sigma: 'σ', varsigma: 'ς',
    tau: 'τ', upsilon: 'υ', phi: 'φ', varphi: 'φ', chi: 'χ', psi: 'ψ', omega: 'ω',
    Gamma: 'Γ', Delta: 'Δ', Theta: 'Θ', Lambda: 'Λ', Xi: 'Ξ', Pi: 'Π', Sigma: 'Σ', Upsilon: 'Υ',
    Phi: 'Φ', Psi: 'Ψ', Omega: 'Ω'
  };
  var TEX_SYMBOLS = {
    to: '→', rightarrow: '→', leftarrow: '←', leftrightarrow: '↔',
    Rightarrow: '⇒', Leftarrow: '⇐', Leftrightarrow: '⇔', implies: '⇒', iff: '⇔',
    le: '≤', leq: '≤', ge: '≥', geq: '≥', ne: '≠', neq: '≠', lt: '<', gt: '>',
    approx: '≈', equiv: '≡', sim: '∼', simeq: '≃', propto: '∝', times: '×', cdot: '·',
    div: '÷', pm: '±', mp: '∓', infty: '∞', sum: 'Σ', prod: '∏', int: '∫', iint: '∬',
    iiint: '∭', oint: '∮', partial: '∂', nabla: '∇', degree: '°', circ: '∘', prime: '′',
    angle: '∠', perp: '⊥', parallel: '∥', in: '∈', notin: '∉', subset: '⊂', subseteq: '⊆',
    supset: '⊃', supseteq: '⊇', cup: '∪', cap: '∩', emptyset: '∅', forall: '∀', exists: '∃',
    therefore: '∴', because: '∵', ldots: '…', cdots: '⋯', dots: '…', vdots: '⋮', ddots: '⋱',
    lvert: '|', rvert: '|', mid: '|', langle: '⟨', rangle: '⟩', lceil: '⌈', rceil: '⌉',
    lfloor: '⌊', rfloor: '⌋', hbar: 'ℏ', ell: 'ℓ', Re: 'ℜ', Im: 'ℑ', aleph: 'ℵ',
    sqrt: '√', quad: ' ', qquad: '  ', ',': ' ', ';': ' ', ':': ' ', '!': '', ' ': ' ',
    '%': '%', '$': '$', '#': '#', '&': '&', '_': '_', '{': '{', '}': '}'
  };
  var SUP_MAP = {
    '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷',
    '8': '⁸', '9': '⁹', '+': '⁺', '-': '⁻', '=': '⁼', '(': '⁽', ')': '⁾', 'n': 'ⁿ',
    'i': 'ⁱ', 'a': 'ᵃ', 'b': 'ᵇ', 'c': 'ᶜ', 'd': 'ᵈ', 'e': 'ᵉ', 'o': 'ᵒ', 'k': 'ᵏ',
    'm': 'ᵐ', 't': 'ᵗ', 'u': 'ᵘ', 'v': 'ᵛ', 'r': 'ʳ', 'x': 'ˣ', 'y': 'ʸ', 'z': 'ᶻ', 'g': 'ᵍ'
  };
  var SUB_MAP = {
    '0': '₀', '1': '₁', '2': '₂', '3': '₃', '4': '₄', '5': '₅', '6': '₆', '7': '₇',
    '8': '₈', '9': '₉', '+': '₊', '-': '₋', '=': '₌', '(': '₍', ')': '₎', 'a': 'ₐ',
    'e': 'ₑ', 'h': 'ₕ', 'i': 'ᵢ', 'j': 'ⱼ', 'k': 'ₖ', 'l': 'ₗ', 'm': 'ₘ', 'n': 'ₙ',
    'o': 'ₒ', 'p': 'ₚ', 'r': 'ᵣ', 's': 'ₛ', 't': 'ₜ', 'u': 'ᵤ', 'v': 'ᵥ', 'x': 'ₓ'
  };

  function mapScript(str, map) {
    var out = '';
    for (var i = 0; i < str.length; i++) {
      var c = str.charAt(i);
      if (map[c] === undefined) return null;
      out += map[c];
    }
    return out;
  }

  function readBraced(src, start) {
    if (src.charAt(start) !== '{') return null;
    var depth = 0;
    for (var i = start; i < src.length; i++) {
      var c = src.charAt(i);
      if (c === '\\') { i++; continue; }
      if (c === '{') depth++;
      else if (c === '}') {
        depth--;
        if (depth === 0) return { content: src.slice(start + 1, i), end: i + 1 };
      }
    }
    return null;
  }

  function readArg(src, start) {
    var i = start;
    while (i < src.length && /\s/.test(src.charAt(i))) i++;
    if (src.charAt(i) === '{') {
      var b = readBraced(src, i);
      if (b) return { content: b.content, end: b.end };
      return null;
    }
    if (i < src.length) return { content: src.charAt(i), end: i + 1 };
    return null;
  }

  // Readable Unicode fallback for a TeX expression (never raw delimiters/commands).
  function plainMath(input) {
    var s = String(input == null ? '' : input).trim();
    if (!s) return '';
    s = s.replace(/\\left\b\s*/g, '').replace(/\\right\b\s*/g, '')
      .replace(/\\(?:displaystyle|textstyle|scriptstyle|limits|nolimits)\b/g, '')
      .replace(/\\q?quad\b/g, ' ').replace(/\\ /g, ' ')
      .replace(/\\[!,;:]/g, ' ');
    s = s.replace(/\\([xX]?(?:rightarrow|leftarrow|Rightarrow|Leftarrow))\s*\{([^{}]*)\}/g, function (all, cmd, label) {
      var arrow = /left/i.test(cmd) ? '←' : /Left/.test(cmd) ? '⇒' : /[xX]Rightarrow|Rightarrow/.test(cmd) ? '⇒' : '→';
      var lab = plainMath(label).trim();
      return ' ' + arrow + (lab ? ' (' + lab + ')' : '') + ' ';
    });
    s = s.replace(/\\begin\s*\{[^{}]*\}/g, ' ').replace(/\\end\s*\{[^{}]*\}/g, ' ');
    s = s.replace(/\\\\/g, ' , ');
    // Fractions (iteratively, including nested groups).
    for (var loop = 0; loop < 40; loop++) {
      var m = /\\[dtc]?frac\b/.exec(s);
      if (!m) break;
      var after = m.index + m[0].length;
      var a = readArg(s, after);
      if (!a) { s = s.slice(0, m.index) + s.slice(after); continue; }
      var b = readArg(s, a.end);
      if (!b) { s = s.slice(0, m.index) + s.slice(after); continue; }
      var num = plainMath(a.content), den = plainMath(b.content);
      var simple = /^[A-Za-z0-9.]+$/.test(num) && /^[A-Za-z0-9.]+$/.test(den);
      var rep = simple ? (num + '/' + den) : ('(' + num + ')/(' + den + ')');
      s = s.slice(0, m.index) + rep + s.slice(b.end);
    }
    // Square roots.
    for (loop = 0; loop < 40; loop++) {
      m = /\\sqrt\b/.exec(s);
      if (!m) break;
      var idx = m.index + m[0].length;
      var opt = null;
      var om = /^\s*\[([^\]]+)\]/.exec(s.slice(idx));
      if (om) { opt = plainMath(om[1]); idx += om[0].length; }
      var arg = readArg(s, idx);
      if (!arg) { s = s.slice(0, m.index) + '√' + s.slice(idx); break; }
      var inner = plainMath(arg.content);
      var sup = opt ? (mapScript(opt, SUP_MAP) || ('^' + opt)) : '';
      s = s.slice(0, m.index) + sup + '√(' + inner + ')' + s.slice(arg.end);
    }
    // Text and decoration wrappers.
    for (loop = 0; loop < 60; loop++) {
      m = /\\(text|textrm|textbf|textit|mathrm|mathbf|mathit|mathsf|mathtt|operatorname|mbox|hbox|overline|underline|bar|hat|vec|dot|ddot|tilde|widehat|widetilde|ce|pu)\b/.exec(s);
      if (!m) break;
      var cmd = m[1];
      var arg2 = readArg(s, m.index + m[0].length);
      if (!arg2) { s = s.slice(0, m.index) + s.slice(m.index + m[0].length); continue; }
      var inner2 = plainMath(arg2.content);
      var rep2 = inner2;
      if (cmd === 'overline') rep2 = inner2 + '\u0305';
      else if (cmd === 'underline') rep2 = inner2 + '\u0332';
      else if (cmd === 'bar') rep2 = inner2 + '\u0304';
      else if (cmd === 'hat' || cmd === 'widehat') rep2 = inner2 + '\u0302';
      else if (cmd === 'tilde' || cmd === 'widetilde') rep2 = inner2 + '\u0303';
      else if (cmd === 'vec') rep2 = inner2 + '\u20D7';
      else if (cmd === 'dot') rep2 = inner2 + '\u0307';
      else if (cmd === 'ddot') rep2 = inner2 + '\u0308';
      s = s.slice(0, m.index) + rep2 + s.slice(arg2.end);
    }
    s = s.replace(/\^\{?\\(?:circ|degree)\}?/g, '°').replace(/\^\{?\\prime\}?/g, '′');
    s = s.replace(/\\%|\\\$|\\#|\\&/g, function (x) { return x.slice(1); });
    s = s.replace(/\\([A-Za-z]+)/g, function (all, name) {
      if (GREEK[name]) return GREEK[name];
      if (TEX_SYMBOLS[name] !== undefined) return TEX_SYMBOLS[name];
      return name;
    });
    // Superscripts and subscripts (Unicode when possible, plain otherwise).
    s = s.replace(/\^\{([^{}]*)\}|\^([A-Za-z0-9+\-=()])/g, function (all, braced, single) {
      var content = braced !== undefined ? plainMath(braced) : single;
      var mapped = mapScript(content, SUP_MAP);
      if (mapped !== null) return mapped;
      return content.length > 1 ? '^(' + content + ')' : '^' + content;
    });
    s = s.replace(/_\{([^{}]*)\}|_([A-Za-z0-9+\-=()])/g, function (all, braced, single) {
      var content = braced !== undefined ? plainMath(braced) : single;
      var mapped = mapScript(content, SUB_MAP);
      if (mapped !== null) return mapped;
      return '_' + content;
    });
    s = s.replace(/[{}]/g, ' ').replace(/&/g, ' ').replace(/~/g, ' ');
    s = s.replace(/->/g, ' → ').replace(/<=/g, ' ≤ ').replace(/>=/g, ' ≥ ').replace(/!=/g, ' ≠ ');
    s = s.replace(/\s+/g, ' ').trim();
    return s;
  }

  function hasKatex() {
    return !!(window.katex && typeof window.katex.renderToString === 'function');
  }

  function renderOne(tex, display) {
    var src = String(tex == null ? '' : tex).trim();
    if (!src) return '';
    var key = (display ? 'D|' : 'I|') + src;
    if (cache.has(key)) return cache.get(key);
    var html = '';
    if (hasKatex()) {
      try {
        html = window.katex.renderToString(src, {
          displayMode: !!display,
          throwOnError: true,
          strict: 'ignore',
          trust: false,
          output: 'html'
        });
      } catch (e) { html = ''; }
    }
    if (cache.size > MAX_CACHE) cache.clear();
    cache.set(key, html);
    return html;
  }

  function looksLikeCurrencyProse(inner) {
    return /^\s*\d[\d,]*(?:\.\d+)?(?:\s+(?:and|or|to)\s*)?\s*$/i.test(inner);
  }

  function looksLikeMathContent(inner) {
    var s = String(inner || '').trim();
    if (!s) return false;
    if (looksLikeCurrencyProse(s)) return false;
    if (/^[\d.,\s]+$/.test(s)) return false;
    if (/^[A-Z]{2,}$/.test(s)) return false; // shell-like $PATH$HOME stays prose
    return /[A-Za-z\\^_{}=<>+\-*\/()\[\]|]/.test(s);
  }

  // Tokenize plain text into [{text}, {tex, display, raw}] respecting simple escaping.
  function tokenize(text) {
    var tokens = [];
    var i = 0, n = text.length, buf = '';
    function flush() { if (buf) { tokens.push({ text: buf }); buf = ''; } }
    while (i < n) {
      var ch = text.charAt(i);
      if (ch === '\\' && text.charAt(i + 1) === '$') {
        buf += '$'; i += 2; continue;
      }
      if (ch === '\\' && text.charAt(i + 1) === '(') {
        var endP = text.indexOf('\\)', i + 2);
        if (endP > i + 2 && endP - i <= 1000) {
          flush(); tokens.push({ tex: text.slice(i + 2, endP), display: false, raw: text.slice(i, endP + 2) });
          i = endP + 2; continue;
        }
      }
      if (ch === '\\' && text.charAt(i + 1) === '[') {
        var endB = text.indexOf('\\]', i + 2);
        if (endB > i + 2 && endB - i <= 4000) {
          flush(); tokens.push({ tex: text.slice(i + 2, endB), display: true, raw: text.slice(i, endB + 2) });
          i = endB + 2; continue;
        }
      }
      if (ch === '$' && text.charAt(i - 1) !== '\\') {
        if (text.charAt(i + 1) === '$') {
          var endD = text.indexOf('$$', i + 2);
          if (endD > i + 2 && endD - i <= 4000) {
            flush(); tokens.push({ tex: text.slice(i + 2, endD), display: true, raw: text.slice(i, endD + 2) });
            i = endD + 2; continue;
          }
        } else {
          var j = i + 1;
          var closed = -1;
          while (j < n) {
            var c = text.charAt(j);
            if (c === '$' && text.charAt(j - 1) !== '\\') {
              var inner = text.slice(i + 1, j);
              if (inner && inner.length <= 1000 && looksLikeMathContent(inner)) closed = j;
              break;
            }
            j++;
          }
          if (closed > i) {
            flush(); tokens.push({ tex: text.slice(i + 1, closed), display: false, raw: text.slice(i, closed + 1) });
            i = closed + 1; continue;
          }
        }
      }
      buf += ch; i++;
    }
    flush();
    return tokens;
  }

  function hasMathCandidate(text) {
    if (!text) return false;
    return (text.indexOf('$') >= 0 || text.indexOf('\\(') >= 0 || text.indexOf('\\[') >= 0);
  }

  function makeNode(token) {
    if (token.text) return document.createTextNode(token.text);
    var html = renderOne(token.tex, token.display);
    var plain = plainMath(token.tex);
    if (!html) {
      var fb = document.createElement('span');
      fb.className = 'zivo-math-fallback' + (token.display ? ' zivo-math-display' : ' zivo-math-inline');
      fb.setAttribute('data-tex', String(token.tex).slice(0, 400));
      fb.setAttribute('data-plain', plain);
      fb.textContent = plain;
      return fb;
    }
    var span = document.createElement('span');
    span.className = 'zivo-math ' + (token.display ? 'zivo-math-display' : 'zivo-math-inline');
    span.setAttribute('data-tex', String(token.tex).slice(0, 400));
    if (token.display) span.setAttribute('data-display', '1');
    span.setAttribute('data-plain', plain);
    span.innerHTML = html;
    return span;
  }

  function skipParent(el) {
    if (!el || el.nodeType !== 1) return false;
    try { if (el.closest && el.closest(SKIP_SELECTOR)) return true; } catch (e) {}
    return false;
  }

  function applyNode(node) {
    if (!node) return false;
    if (node.nodeType === 3) {
      applyTextNode(node);
      return true;
    }
    if (node.nodeType !== 1 && node.nodeType !== 9 && node.nodeType !== 11) return false;
    if (node.nodeType === 1 && skipParent(node)) return false;
    if (!hasMathCandidate(node.textContent || '')) return false;
    var walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT, {
      acceptNode: function (t) {
        if (!t.nodeValue || !hasMathCandidate(t.nodeValue)) return NodeFilter.FILTER_REJECT;
        if (skipParent(t.parentElement)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [];
    var cur;
    while ((cur = walker.nextNode())) nodes.push(cur);
    var changed = false;
    for (var k = 0; k < nodes.length; k++) {
      if (applyTextNode(nodes[k])) changed = true;
    }
    return changed;
  }

  function applyTextNode(node) {
    if (!node || !node.parentNode) return false;
    var text = node.nodeValue || '';
    if (!hasMathCandidate(text)) return false;
    if (skipParent(node.parentElement)) return false;
    var tokens = tokenize(text);
    var hasMath = false;
    for (var i = 0; i < tokens.length; i++) { if (tokens[i].tex !== undefined) { hasMath = true; break; } }
    if (!hasMath) {
      // Unescape literal \$ so "\$5" reads as "$5", but do not loop forever on repeated applies.
      var plain = '';
      for (var q = 0; q < tokens.length; q++) plain += tokens[q].text || '';
      if (plain && plain !== text) { try { node.nodeValue = plain; return true; } catch (e) { return false; } }
      return false;
    }
    var frag = document.createDocumentFragment();
    var produced = 0;
    for (var t = 0; t < tokens.length; t++) {
      var n = makeNode(tokens[t]);
      if (n.nodeType === 1) produced++;
      frag.appendChild(n);
    }
    if (!produced) return false;
    try { node.parentNode.replaceChild(frag, node); } catch (e) { return false; }
    return true;
  }

  function applyAll(root) {
    var host = root || document;
    try { applyNode(host); } catch (e) { /* rendering must never break the UI */ }
    return true;
  }

  // Render a plain string into a DocumentFragment (safe: tokens only, no raw HTML).
  function fragment(text) {
    var frag = document.createDocumentFragment();
    var tokens = tokenize(String(text == null ? '' : text));
    for (var i = 0; i < tokens.length; i++) frag.appendChild(makeNode(tokens[i]));
    return frag;
  }

  // Replace an element's content with math-aware content (falls back to readable plain math).
  function setText(el, text) {
    if (!el) return el;
    el.textContent = '';
    var raw = String(text == null ? '' : text);
    if (!raw) return el;
    if (!hasMathCandidate(raw)) { el.textContent = raw; return el; }
    el.appendChild(fragment(raw));
    return el;
  }

  window.ZivoMath = {
    version: '1.1.0',
    available: hasKatex,
    apply: applyNode,
    applyAll: applyAll,
    render: renderOne,
    tokenize: tokenize,
    setText: setText,
    fragment: fragment,
    plain: plainMath,
    hasMath: function (text) { return hasMathCandidate(String(text || '')); }
  };
  try { window.dispatchEvent(new Event('zivo-vendor-ready')); } catch (e) {}
})();
