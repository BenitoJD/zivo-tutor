/* ZivoRich: safe rich-text renderer for chat replies and model-authored fields.
 *
 * Supports a deliberately small Markdown subset (paragraphs, headings, bullet and
 * numbered lists, fenced and inline code, blockquotes, tables, bold, italic,
 * strikethrough, safe http(s) links and bare URLs) plus KaTeX math ($...$, $$...$$,
 * \(...\), \[...\]) and bare LaTeX commands converted to readable plain text.
 *
 * Design rules:
 * - DOM nodes only: model text never enters innerHTML except through ZivoMath's
 *   sanitized KaTeX output (trust:false).
 * - Plain text without rich markers takes a fast path so existing plain replies keep
 *   the exact same textContent, word-reveal and timing behaviour.
 * - No external requests, no gradients/shadows/filters: styling lives in index.html.
 * - Math that cannot be typeset degrades to readable text, never raw TeX delimiters.
 */
(function () {
  'use strict';
  if (window.ZivoRich && window.ZivoRich.version) return;

  var PH_OPEN = '\uE000', PH_CLOSE = '\uE001';

  var TEX_CMDS = {
    frac: 1, dfrac: 1, tfrac: 1, cfrac: 1, sqrt: 1, times: 1, cdot: 1, div: 1, pm: 1, mp: 1,
    le: 1, leq: 1, ge: 1, geq: 1, ne: 1, neq: 1, approx: 1, equiv: 1, sim: 1,
    to: 1, rightarrow: 1, leftarrow: 1, leftrightarrow: 1, Rightarrow: 1, Leftarrow: 1,
    Leftrightarrow: 1, implies: 1, iff: 1, infty: 1, sum: 1, prod: 1, int: 1, partial: 1,
    alpha: 1, beta: 1, gamma: 1, delta: 1, theta: 1, lambda: 1, mu: 1, nu: 1, omega: 1,
    sigma: 1, tau: 1, phi: 1, varphi: 1, chi: 1, psi: 1, epsilon: 1, varepsilon: 1,
    Delta: 1, Omega: 1, Sigma: 1, Pi: 1, Gamma: 1, Lambda: 1, Theta: 1, Phi: 1, Psi: 1,
    Xi: 1, pi: 1, rho: 1, text: 1, textrm: 1, textbf: 1, textit: 1, mathrm: 1, mathbf: 1,
    mathit: 1, mathsf: 1, mathtt: 1, operatorname: 1, mbox: 1, vec: 1, hat: 1, bar: 1,
    overline: 1, underline: 1, tilde: 1, widehat: 1, widetilde: 1, begin: 1, end: 1,
    circ: 1, degree: 1, prime: 1, ldots: 1, cdots: 1, dots: 1, nabla: 1, angle: 1, perp: 1,
    parallel: 1, in: 1, notin: 1, subset: 1, subseteq: 1, supset: 1, cup: 1, cap: 1,
    emptyset: 1, forall: 1, exists: 1, therefore: 1, because: 1, left: 1, right: 1,
    displaystyle: 1, textstyle: 1, limits: 1, nolimits: 1, quad: 1, qquad: 1,
    sin: 1, cos: 1, tan: 1, log: 1, ln: 1, lim: 1, dot: 1, ddot: 1
  };

  function mathAvailable() {
    return !!(window.ZivoMath && typeof window.ZivoMath.render === 'function' &&
      typeof window.ZivoMath.tokenize === 'function');
  }

  function plainMath(tex) {
    try {
      if (window.ZivoMath && typeof window.ZivoMath.plain === 'function') return window.ZivoMath.plain(tex);
    } catch (e) {}
    return String(tex == null ? '' : tex).replace(/\\[A-Za-z]+/g, '').replace(/[${}]/g, '');
  }

  function readBraceAt(text, start) {
    if (text.charAt(start) !== '{') return null;
    var depth = 0;
    for (var i = start; i < text.length; i++) {
      var c = text.charAt(i);
      if (c === '\\') { i++; continue; }
      if (c === '{') depth++;
      else if (c === '}') {
        depth--;
        if (depth === 0) return { content: text.slice(start + 1, i), end: i + 1 };
      }
    }
    return null;
  }

  // Convert bare LaTeX commands such as \frac{m}{V} or \rho_{ice} that appear without
  // math delimiters into readable Unicode text. Unknown backslash sequences stay intact.
  function bareTexToPlain(text) {
    if (!text || text.indexOf('\\') < 0) return text;
    text = text.replace(/\\\$/g, '$');
    if (text.indexOf('\\') < 0) return text;
    var out = '', i = 0, n = text.length;
    while (i < n) {
      var ch = text.charAt(i);
      if (ch !== '\\') { out += ch; i++; continue; }
      var m = /^\\([A-Za-z]+)/.exec(text.slice(i));
      if (!m || !TEX_CMDS[m[1]]) { out += ch; i++; continue; }
      var j = i + m[0].length;
      var raw = m[0];
      // Consume immediate sub/superscript groups so \rho_{ice} stays one unit.
      var k = j;
      if (text.charAt(k) === '_' || text.charAt(k) === '^') {
        var op = text.charAt(k);
        if (text.charAt(k + 1) === '{') {
          var sb = readBraceAt(text, k + 1);
          if (sb) { raw += text.slice(k, sb.end); j = sb.end; }
        } else if (k + 1 < n) { raw += text.slice(k, k + 2); j = k + 2; }
      }
      // Consume up to four brace/bracket arguments (including whitespace between them).
      for (var a = 0; a < 4; a++) {
        var p = j;
        while (p < n && /\s/.test(text.charAt(p))) p++;
        if (text.charAt(p) === '{') {
          var br = readBraceAt(text, p);
          if (!br) break;
          raw += text.slice(j, br.end); j = br.end; continue;
        }
        if (text.charAt(p) === '[') {
          var close = text.indexOf(']', p + 1);
          if (close > p + 1) { raw += text.slice(j, close + 1); j = close + 1; continue; }
        }
        break;
      }
      out += plainMath(raw);
      i = j;
    }
    return out;
  }

  function hasBareTex(text) {
    if (!text || text.indexOf('\\') < 0) return false;
    var re = /\\[A-Za-z]+/g, m;
    while ((m = re.exec(text))) {
      if (TEX_CMDS[m[0].slice(1)]) return true;
    }
    return false;
  }

  function mathTokensFor(text) {
    if (mathAvailable()) {
      try { return window.ZivoMath.tokenize(text); } catch (e) {}
    }
    return [{ text: text }];
  }

  function hasMathToken(text) {
    if (!text) return false;
    if (text.indexOf('$') < 0 && text.indexOf('\\(') < 0 && text.indexOf('\\[') < 0) return false;
    var tokens = mathTokensFor(text);
    for (var i = 0; i < tokens.length; i++) { if (tokens[i].tex !== undefined) return true; }
    return false;
  }

  function hasInlineMarkdown(text) {
    if (!text) return false;
    if (text.indexOf('`') >= 0 && /`[^`\n]+`/.test(text)) return true;
    if (text.indexOf('**') >= 0 && /\*\*[^*\n]+\*\*/.test(text)) return true;
    if (text.indexOf('__') >= 0 && /__[^_\n]+__/.test(text)) return true;
    if (text.indexOf('~~') >= 0 && /~~[^~\n]+~~/.test(text)) return true;
    if (text.indexOf('*') >= 0 && /(^|[^*\w])\*[^*\s][^*\n]*?\*($|[^\w*])/.test(text)) return true;
    if (text.indexOf('_') >= 0 && /(^|[\s(])_[^_\s][^_\n]*?_($|[\s).,;:!?])/.test(text)) return true;
    if (text.indexOf('](') >= 0 && /\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)/.test(text)) return true;
    if (text.indexOf('://') >= 0 && /(^|[\s(])https?:\/\/[^\s<>"']+/.test(text)) return true;
    return false;
  }

  function hasAny(text) {
    text = String(text == null ? '' : text);
    if (!text) return false;
    if (text.indexOf('\\$') >= 0) return true;
    if (hasMathToken(text) || hasBareTex(text) || hasInlineMarkdown(text)) return true;
    if (/^\s{0,3}(?:#{1,6}\s+\S|[-*+]\s+\S|\d{1,3}[.)]\s+\S|>\s?\S|```|~~~)/m.test(text)) return true;
    if (text.indexOf('|') >= 0 && /\n\s*\|?\s*:?-{2,}:?\s*\|/.test(text)) return true;
    if (/^\s{0,3}(?:-\s*){3,}\s*$/m.test(text) || /^\s{0,3}(?:\*\s*){3,}\s*$/m.test(text)) return true;
    return false;
  }

  function looksBlockMarkdown(text) {
    if (!text) return false;
    if (/^\s{0,3}(?:```|~~~)/m.test(text)) return true;
    if (/^\s{0,3}#{1,6}\s+\S/m.test(text)) return true;
    if (/^\s{0,3}(?:[-*+]|\d{1,3}[.)])\s+\S/m.test(text)) return true;
    if (/^\s{0,3}>\s?\S/m.test(text)) return true;
    if (text.indexOf('|') >= 0 && /(?:^|\n)\s*\|?\s*:?-{2,}:?\s*\|/.test(text)) return true;
    if (/^\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})\s*$/m.test(text)) return true;
    if (/(?:^|\n)\s*(?:\$\$|\\\[)/.test(text)) return true;
    return false;
  }

  function makeMathNode(tex, display, opts) {
    opts = opts || {};
    var src = String(tex == null ? '' : tex).trim();
    var plain = plainMath(src);
    var el;
    var html = '';
    if (!opts.exportPlain && mathAvailable() && window.ZivoMath.available && window.ZivoMath.available()) {
      try { html = window.ZivoMath.render(src, !!display); } catch (e) { html = ''; }
    }
    if (html) {
      el = document.createElement('span');
      el.className = 'zivo-math ' + (display ? 'zivo-math-display' : 'zivo-math-inline');
      el.setAttribute('data-tex', src.slice(0, 400));
      if (display) el.setAttribute('data-display', '1');
      el.setAttribute('data-plain', plain);
      el.setAttribute('aria-label', plain);
      try { el.innerHTML = html; } catch (e) { el.textContent = plain; }
    } else {
      el = document.createElement('span');
      el.className = 'zivo-math-fallback' + (display ? ' zivo-math-display' : ' zivo-math-inline');
      el.setAttribute('data-tex', src.slice(0, 400));
      el.setAttribute('data-plain', plain);
      el.textContent = display ? plain : plain;
    }
    return el;
  }

  function appendRevealAtom(parent, el, opts) {
    if (opts.reveal && el && el.nodeType === 1) {
      el.classList.add('reveal-word');
      if (el.classList.contains('zivo-math-display')) el.classList.add('rt-reveal-block');
      if (opts.units) opts.units.push(el);
    }
    parent.appendChild(el);
  }

  function appendText(parent, text, opts) {
    if (!text) return;
    var converted = bareTexToPlain(text);
    if (!opts.reveal) { parent.appendChild(document.createTextNode(converted)); return; }
    var parts = converted.split(/(\s+)/);
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (!p) continue;
      if (/^\s+$/.test(p)) { parent.appendChild(document.createTextNode(p)); continue; }
      var sp = document.createElement('span');
      sp.className = 'reveal-word';
      sp.textContent = p;
      parent.appendChild(sp);
      if (opts.units) opts.units.push(sp);
    }
  }

  function splitCodeSpans(text) {
    var out = [], i = 0, n = text.length, buf = '';
    while (i < n) {
      if (text.charAt(i) === '`') {
        var run = 0;
        while (text.charAt(i + run) === '`') run++;
        var ticks = text.substr(i, run);
        var end = text.indexOf(ticks, i + run);
        if (end > i + run) {
          if (buf) { out.push({ text: buf }); buf = ''; }
          var code = text.slice(i + run, end);
          if (code.length > 1 && code.charAt(0) === ' ' && code.charAt(code.length - 1) === ' ') code = code.slice(1, -1);
          out.push({ code: code });
          i = end + run;
          continue;
        }
        buf += ticks;
        i += run;
        continue;
      }
      buf += text.charAt(i);
      i++;
    }
    if (buf) out.push({ text: buf });
    return out;
  }

  function isWordChar(ch) { return !!ch && /[A-Za-z0-9]/.test(ch); }

  function findDelim(work, from, delim, opts) {
    var idx = work.indexOf(delim, from);
    var n = delim.length;
    while (idx >= 0) {
      var before = work.charAt(idx - 1);
      if (delim.charAt(0) === '*' || delim.charAt(0) === '_') {
        // Skip delimiter runs longer than the requested marker for single markers.
        if (n === 1 && (work.charAt(idx - 1) === delim || work.charAt(idx + 1) === delim)) {
          idx = work.indexOf(delim, idx + 1);
          continue;
        }
      }
      var inner = work.slice(from, idx);
      if (inner.length && !/^\s|\s$/.test(inner)) {
        if (delim === '_' && (isWordChar(work.charAt(idx + 1)) || isWordChar(work.charAt(from - 1)))) {
          idx = work.indexOf(delim, idx + 1);
          continue;
        }
        return idx;
      }
      idx = work.indexOf(delim, idx + 1);
    }
    return -1;
  }

  function appendInlineNodes(parent, work, atoms, opts) {
    var i = 0, n = work.length, buf = '';
    function flushBuf() { if (buf) { appendText(parent, buf, opts); buf = ''; } }
    while (i < n) {
      var ch = work.charAt(i);
      if (ch === PH_OPEN) {
        var close = work.indexOf(PH_CLOSE, i + 1);
        if (close > i + 1) {
          var idx = Number(work.slice(i + 1, close));
          if (Number.isInteger(idx) && atoms[idx]) {
            flushBuf();
            appendRevealAtom(parent, atoms[idx].cloneNode ? atoms[idx] : atoms[idx], opts);
            i = close + 1;
            continue;
          }
        }
      }
      if (ch === '\\' && i + 1 < n && /[\\`*_{}[\]()#+\-.!~|>]/.test(work.charAt(i + 1))) {
        buf += work.charAt(i + 1);
        i += 2;
        continue;
      }
      // Markdown link: [label](http(s)://...)
      if (ch === '[') {
        var lm = /^\[([^\]\n]*)\]\((https?:\/\/[^\s()]+)\)/.exec(work.slice(i));
        if (lm) {
          flushBuf();
          var a = document.createElement('a');
          a.className = 'rt-link';
          a.setAttribute('href', lm[2]);
          a.setAttribute('target', '_blank');
          a.setAttribute('rel', 'noopener noreferrer');
          var label = lm[1] || lm[2];
          appendInlineNodes(a, label, atoms, opts);
          parent.appendChild(a);
          i += lm[0].length;
          continue;
        }
      }
      // Bare URL autolinking for prose.
      if (opts.autolink && (ch === 'h') && /^https?:\/\//.test(work.slice(i, i + 8)) &&
          (i === 0 || /[\s(<>"']/.test(work.charAt(i - 1)))) {
        var um = /^https?:\/\/[^\s<>"')\]]+/.exec(work.slice(i));
        if (um && um[0].length > 10) {
          var url = um[0];
          var trail = '';
          while (/[.,;:!?]$/.test(url)) { trail = url.charAt(url.length - 1) + trail; url = url.slice(0, -1); }
          if (url.indexOf('://') > 0 && url.length > 10) {
            flushBuf();
            var ua = document.createElement('a');
            ua.className = 'rt-link';
            ua.setAttribute('href', url);
            ua.setAttribute('target', '_blank');
            ua.setAttribute('rel', 'noopener noreferrer');
            appendText(ua, url, opts);
            parent.appendChild(ua);
            if (trail) buf += trail;
            i += um[0].length;
            continue;
          }
        }
      }
      // Emphasis and strikethrough markers.
      if (ch === '*' || ch === '_' || ch === '~') {
        var three = work.substr(i, 3), two = work.substr(i, 2);
        if (ch === '*' && three === '***') {
          var e3 = work.indexOf('***', i + 3);
          if (e3 > i + 3 && !/^\s|\s$/.test(work.slice(i + 3, e3))) {
            flushBuf();
            var strongEm = document.createElement('strong');
            var emNested = document.createElement('em');
            appendInlineNodes(emNested, work.slice(i + 3, e3), atoms, opts);
            strongEm.appendChild(emNested);
            parent.appendChild(strongEm);
            i = e3 + 3;
            continue;
          }
        }
        if ((two === '**' || two === '__') && work.charAt(i + 2) && !/\s/.test(work.charAt(i + 2))) {
          var endS = findDelim(work, i + 2, two, opts);
          if (endS > i + 2) {
            flushBuf();
            var strong = document.createElement('strong');
            appendInlineNodes(strong, work.slice(i + 2, endS), atoms, opts);
            parent.appendChild(strong);
            i = endS + 2;
            continue;
          }
        }
        if (two === '~~' && work.charAt(i + 2) && !/\s/.test(work.charAt(i + 2))) {
          var endT = findDelim(work, i + 2, '~~', opts);
          if (endT > i + 2) {
            flushBuf();
            var strike = document.createElement('s');
            strike.className = 'rt-strike';
            appendInlineNodes(strike, work.slice(i + 2, endT), atoms, opts);
            parent.appendChild(strike);
            i = endT + 2;
            continue;
          }
        }
        if (ch === '*' && work.charAt(i + 1) && !/\s/.test(work.charAt(i + 1)) && work.charAt(i + 1) !== '*') {
          var endI = findDelim(work, i + 1, '*', opts);
          if (endI > i + 1) {
            flushBuf();
            var em = document.createElement('em');
            appendInlineNodes(em, work.slice(i + 1, endI), atoms, opts);
            parent.appendChild(em);
            i = endI + 1;
            continue;
          }
        }
        if (ch === '_' && work.charAt(i + 1) && !/\s/.test(work.charAt(i + 1)) && !isWordChar(work.charAt(i - 1)) && work.charAt(i + 1) !== '_') {
          var endU = findDelim(work, i + 1, '_', opts);
          if (endU > i + 1) {
            flushBuf();
            var emU = document.createElement('em');
            appendInlineNodes(emU, work.slice(i + 1, endU), atoms, opts);
            parent.appendChild(emU);
            i = endU + 1;
            continue;
          }
        }
      }
      buf += ch;
      i++;
    }
    flushBuf();
  }

  function processInlineText(parent, text, opts) {
    var tokens = mathTokensFor(text);
    var hasTex = false;
    for (var t = 0; t < tokens.length; t++) { if (tokens[t].tex !== undefined) { hasTex = true; break; } }
    if (!hasTex && !hasInlineMarkdown(text) && !hasBareTex(text)) {
      appendText(parent, text, opts);
      return;
    }
    var atoms = [];
    var work = '';
    for (var i = 0; i < tokens.length; i++) {
      var tk = tokens[i];
      if (tk.tex !== undefined) {
        atoms.push(makeMathNode(tk.tex, !!tk.display, opts));
        work += PH_OPEN + (atoms.length - 1) + PH_CLOSE;
      } else if (tk.text) {
        work += tk.text;
      } else if (tk.raw) {
        work += tk.raw;
      }
    }
    // Clone math nodes on reuse inside recursive calls is unnecessary: placeholders are unique.
    appendInlineNodes(parent, work, atoms, opts);
  }

  function appendInline(parent, text, opts) {
    var segs = splitCodeSpans(text);
    for (var i = 0; i < segs.length; i++) {
      var seg = segs[i];
      if (seg.code !== undefined) {
        var code = document.createElement('code');
        code.className = 'rt-inline-code';
        code.textContent = seg.code;
        appendRevealAtom(parent, code, opts);
      } else if (seg.text) {
        processInlineText(parent, seg.text, opts);
      }
    }
  }

  function isTableSeparator(line) {
    return /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line);
  }

  function splitTableRow(line) {
    var s = String(line).trim();
    if (s.charAt(0) === '|') s = s.slice(1);
    if (s.charAt(s.length - 1) === '|') s = s.slice(0, -1);
    var cells = [], cur = '', i = 0, inCode = false, inMath = false;
    while (i < s.length) {
      var c = s.charAt(i);
      if (c === '\\' && s.charAt(i + 1) === '|') { cur += '|'; i += 2; continue; }
      if (c === '`') inCode = !inCode;
      else if (c === '$' && !inCode) inMath = !inMath;
      if (c === '|' && !inCode && !inMath) { cells.push(cur.trim()); cur = ''; i++; continue; }
      cur += c; i++;
    }
    cells.push(cur.trim());
    return cells;
  }

  function tableAlignments(sepLine) {
    var cells = splitTableRow(sepLine), out = [];
    for (var i = 0; i < cells.length; i++) {
      var c = cells[i];
      var left = c.charAt(0) === ':', right = c.charAt(c.length - 1) === ':';
      out.push(left && right ? 'center' : right ? 'right' : left ? 'left' : '');
    }
    return out;
  }

  function matchListLine(line) {
    var m = /^(\s{0,3})([-*+]|\d{1,3}[.)])\s+(.*)$/.exec(line);
    if (!m) return null;
    var marker = m[2];
    var ordered = /\d/.test(marker);
    return { indent: m[1].length, marker: marker, ordered: ordered, text: m[3] };
  }

  function startsBlock(line, nextLine) {
    if (!line) return true;
    if (/^\s{0,3}(?:```|~~~)/.test(line)) return true;
    if (/^\s{0,3}#{1,6}\s+\S/.test(line)) return true;
    if (/^\s{0,3}>\s?/.test(line)) return true;
    if (/^\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})\s*$/.test(line)) return true;
    if (/^\s{0,3}\$\$\s*$/.test(line) || /^\s{0,3}\\\[\s*$/.test(line)) return true;
    if (matchListLine(line)) return true;
    if (line.indexOf('|') >= 0 && nextLine !== undefined && isTableSeparator(nextLine)) return true;
    return false;
  }

  function renderList(lines, start, baseOpts) {
    var first = matchListLine(lines[start]);
    var ordered = first.ordered;
    var baseIndent = first.indent;
    var list = document.createElement(ordered ? 'ol' : 'ul');
    list.className = 'rt-list' + (ordered ? ' rt-ol' : ' rt-ul');
    if (ordered) {
      var startNum = parseInt(first.marker, 10);
      if (isFinite(startNum) && startNum !== 1) list.setAttribute('start', String(startNum));
    }
    var i = start;
    var li = null;
    function addItem(content) {
      li = document.createElement('li');
      li.className = 'rt-li';
      var t = content;
      var task = /^\[( |x|X)\]\s+/.exec(t);
      if (task) {
        t = t.slice(task[0].length);
        var box = document.createElement('span');
        box.className = 'rt-task';
        box.textContent = task[1].toLowerCase() === 'x' ? '☑ ' : '☐ ';
        li.appendChild(box);
      }
      appendInline(li, t, baseOpts);
      list.appendChild(li);
    }
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; break; }
      var m = matchListLine(line);
      if (m && m.ordered === ordered && m.indent <= baseIndent + 1) { addItem(m.text); i++; continue; }
      if (m && m.indent > baseIndent + 1 && li) {
        // Nested list inside the current item.
        var nested = renderList(lines, i, baseOpts);
        li.appendChild(nested.el);
        i = nested.next;
        continue;
      }
      // Lazy continuation line for the current item.
      if (li && !startsBlock(line)) {
        li.appendChild(document.createTextNode('\n'));
        appendInline(li, line.trim(), baseOpts);
        i++;
        continue;
      }
      break;
    }
    return { el: list, next: i };
  }

  function renderBlocks(parent, text, opts) {
    var lines = text.replace(/\r\n?/g, '\n').split('\n');
    var i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; continue; }
      var fenceM = /^\s{0,3}(```+|~~~+)\s*([A-Za-z0-9_+.-]*)\s*$/.exec(line);
      if (fenceM) {
        var fenceChar = fenceM[1].charAt(0), fenceLen = fenceM[1].length;
        var codeLines = [];
        i++;
        while (i < lines.length) {
          var closeM = /^\s{0,3}(`{3,}|~{3,})\s*$/.exec(lines[i]);
          if (closeM && closeM[1].charAt(0) === fenceChar && closeM[1].length >= fenceLen) { i++; break; }
          codeLines.push(lines[i]); i++;
        }
        var pre = document.createElement('pre');
        pre.className = 'rt-code';
        if (fenceM[2]) {
          pre.setAttribute('data-lang', fenceM[2]);
          var lang = document.createElement('span');
          lang.className = 'rt-code-lang';
          lang.textContent = fenceM[2];
          pre.appendChild(lang);
        }
        var codeEl = document.createElement('code');
        codeEl.textContent = codeLines.join('\n');
        pre.appendChild(codeEl);
        appendRevealAtom(parent, pre, opts);
        continue;
      }
      // Display math block.
      var trimmed = line.trim();
      if (trimmed === '$$' || trimmed === '\\[') {
        var closer = trimmed === '$$' ? '$$' : '\\]';
        var mathLines = [];
        i++;
        while (i < lines.length && lines[i].trim() !== closer) { mathLines.push(lines[i]); i++; }
        if (i < lines.length) i++;
        var mnode = makeMathNode(mathLines.join('\n'), true, opts);
        appendRevealAtom(parent, mnode, opts);
        continue;
      }
      var dm = /^\$\$([\s\S]+?)\$\$\s*$/.exec(line) || /^\\\[([\s\S]+?)\\\]\s*$/.exec(line);
      if (dm) {
        var singleMath = makeMathNode(dm[1], true, opts);
        appendRevealAtom(parent, singleMath, opts);
        i++;
        continue;
      }
      var hm = /^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
      if (hm) {
        var lvl = Math.min(6, hm[1].length);
        var htag = lvl <= 1 ? 'h2' : lvl === 2 ? 'h3' : lvl === 3 ? 'h4' : lvl === 4 ? 'h5' : 'h6';
        var h = document.createElement(htag);
        h.className = 'rt-h rt-h' + lvl;
        appendInline(h, hm[2], opts);
        parent.appendChild(h);
        i++;
        continue;
      }
      if (/^\s{0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})\s*$/.test(line)) {
        var hr = document.createElement('hr');
        hr.className = 'rt-hr';
        parent.appendChild(hr);
        i++;
        continue;
      }
      // Blockquote.
      if (/^\s{0,3}>/.test(line)) {
        var qLines = [];
        while (i < lines.length && /^\s{0,3}>/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s{0,3}>\s?/, ''));
          i++;
        }
        var quote = document.createElement('blockquote');
        quote.className = 'rt-quote';
        var qText = qLines.join('\n');
        if (looksBlockMarkdown(qText)) renderBlocks(quote, qText, opts);
        else appendInline(quote, qText, opts);
        parent.appendChild(quote);
        continue;
      }
      // Table: header row followed by separator row.
      if (line.indexOf('|') >= 0 && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        var header = splitTableRow(line);
        var aligns = tableAlignments(lines[i + 1]);
        var rows = [];
        var ti = i + 2;
        while (ti < lines.length && lines[ti].trim() && lines[ti].indexOf('|') >= 0 && !startsBlock(lines[ti])) {
          rows.push(splitTableRow(lines[ti]));
          ti++;
        }
        var wrap = document.createElement('div');
        wrap.className = 'rt-table-wrap';
        var table = document.createElement('table');
        table.className = 'rt-table';
        var thead = document.createElement('thead');
        var htr = document.createElement('tr');
        for (var c = 0; c < header.length; c++) {
          var th = document.createElement('th');
          if (aligns[c]) th.style.textAlign = aligns[c];
          appendInline(th, header[c], opts);
          htr.appendChild(th);
        }
        thead.appendChild(htr); table.appendChild(thead);
        var tbody = document.createElement('tbody');
        for (var r = 0; r < rows.length; r++) {
          var tr = document.createElement('tr');
          for (var cc = 0; cc < header.length; cc++) {
            var td = document.createElement('td');
            if (aligns[cc]) td.style.textAlign = aligns[cc];
            appendInline(td, rows[r][cc] || '', opts);
            tr.appendChild(td);
          }
          tbody.appendChild(tr);
        }
        table.appendChild(tbody); wrap.appendChild(table);
        parent.appendChild(wrap);
        i = ti;
        continue;
      }
      var lm = matchListLine(line);
      if (lm) {
        var res = renderList(lines, i, opts);
        parent.appendChild(res.el);
        i = res.next;
        continue;
      }
      // Paragraph: gather until blank or the start of another block.
      var pLines = [];
      while (i < lines.length && lines[i].trim()) {
        if (pLines.length && startsBlock(lines[i], lines[i + 1])) break;
        if (!pLines.length && lines[i].indexOf('|') >= 0 && i + 1 < lines.length && isTableSeparator(lines[i + 1])) break;
        pLines.push(lines[i].replace(/\s+$/, ''));
        i++;
      }
      var p = document.createElement('p');
      p.className = 'rt-p';
      appendInline(p, pLines.join('\n'), opts);
      parent.appendChild(p);
    }
  }

  function renderFlow(parent, text, opts) {
    var segs = splitCodeSpans(text);
    for (var i = 0; i < segs.length; i++) {
      var seg = segs[i];
      if (seg.code !== undefined) {
        var code = document.createElement('code');
        code.className = 'rt-inline-code';
        code.textContent = seg.code;
        appendRevealAtom(parent, code, opts);
      } else if (seg.text) {
        processInlineText(parent, seg.text, opts);
      }
    }
  }

  function renderInto(el, text, opts) {
    if (!el) return null;
    opts = opts || {};
    var raw = String(text == null ? '' : text);
    var units = [];
    var o = {
      reveal: !!opts.reveal,
      autolink: opts.autolink !== false,
      exportPlain: !!opts.exportPlain,
      units: units
    };
    el.textContent = '';
    if (!raw) return { units: units, rich: false };
    if (!hasAny(raw)) {
      el.textContent = raw;
      return { units: units, rich: false };
    }
    if (looksBlockMarkdown(raw)) renderBlocks(el, raw, o);
    else renderFlow(el, raw, o);
    return { units: units, rich: true, block: looksBlockMarkdown(raw) };
  }

  var APPLY_SKIP = 'code, pre, kbd, samp, script, style, textarea, input, select, svg, math, .katex, .zivo-math, .zivo-math-fallback, .no-math, [data-no-math], [data-zivo-rich], .cmdk-input, .set-input';

  function skipApply(el) {
    if (!el || el.nodeType !== 1) return false;
    try { if (el.closest && el.closest(APPLY_SKIP)) return true; } catch (e) {}
    return false;
  }

  function applyTextNode(node) {
    if (!node || !node.parentNode) return false;
    var text = node.nodeValue || '';
    if (!text) return false;
    if (skipApply(node.parentElement)) return false;
    if (!hasMathToken(text) && !hasInlineMarkdown(text) && !hasBareTex(text)) return false;
    var frag = document.createDocumentFragment();
    try { appendInline(frag, text, { reveal: false, autolink: true }); } catch (e) { return false; }
    if (!frag.firstChild) return false;
    try { node.parentNode.replaceChild(frag, node); return true; } catch (e) { return false; }
  }

  function apply(root) {
    var host = root || document;
    if (!host) return false;
    if (host.nodeType === 3) { applyTextNode(host); return true; }
    if (host.nodeType !== 1 && host.nodeType !== 9 && host.nodeType !== 11) return false;
    if (host.nodeType === 1 && skipApply(host)) return false;
    var walker = document.createTreeWalker(host, NodeFilter.SHOW_TEXT, {
      acceptNode: function (t) {
        if (!t.nodeValue || (!hasMathToken(t.nodeValue) && !hasInlineMarkdown(t.nodeValue) && !hasBareTex(t.nodeValue))) return NodeFilter.FILTER_REJECT;
        if (skipApply(t.parentElement)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    var nodes = [], cur;
    while ((cur = walker.nextNode())) nodes.push(cur);
    var changed = false;
    for (var i = 0; i < nodes.length; i++) { if (applyTextNode(nodes[i])) changed = true; }
    return changed;
  }

  function collectPlain(node, out) {
    if (node.nodeType === 3) { out.push(node.nodeValue || ''); return; }
    if (node.nodeType !== 1 && node.nodeType !== 11 && node.nodeType !== 9) return;
    var el = node.nodeType === 1 ? node : null;
    if (el && (el.classList.contains('zivo-math') || el.classList.contains('zivo-math-fallback'))) {
      var dp = el.getAttribute('data-plain');
      out.push(dp != null ? dp : (el.textContent || ''));
      return;
    }
    if (el && el.classList.contains('rt-code')) {
      out.push('\n' + (el.textContent || '') + '\n');
      return;
    }
    if (el && el.tagName === 'BR') { out.push('\n'); return; }
    if (el && el.tagName === 'LI') {
      var parent = el.parentElement;
      if (parent && parent.tagName === 'OL') {
        var idx = 1;
        for (var sib = parent.firstElementChild; sib && sib !== el; sib = sib.nextElementSibling) if (sib.tagName === 'LI') idx++;
        var startAttr = Number(parent.getAttribute('start'));
        out.push(((isFinite(startAttr) && startAttr > 0 ? startAttr : 1) + idx - 1) + '. ');
      } else {
        out.push('- ');
      }
    }
    if (el && el.tagName === 'TR') {
      var cells = [];
      for (var ch = el.firstElementChild; ch; ch = ch.nextElementSibling) {
        if (ch.tagName === 'TH' || ch.tagName === 'TD') cells.push(collectPlainToString(ch).trim());
      }
      out.push('\n' + cells.join(' | ') + '\n');
      return;
    }
    var isLi = el && el.tagName === 'LI';
    var block = el && /^(P|DIV|H[1-6]|UL|OL|BLOCKQUOTE|TABLE|THEAD|TBODY|PRE|HR|SECTION)$/.test(el.tagName);
    if (block) out.push('\n');
    for (var n = node.firstChild; n; n = n.nextSibling) collectPlain(n, out);
    if (isLi || block) out.push('\n');
  }

  function collectPlainToString(node) {
    var out = [];
    collectPlain(node, out);
    return out.join('');
  }

  function toPlain(text) {
    var raw = String(text == null ? '' : text);
    if (!raw) return '';
    if (!hasAny(raw)) return raw;
    var host = document.createElement('div');
    renderInto(host, raw, { reveal: false, autolink: false, exportPlain: true });
    var s = collectPlainToString(host);
    s = s.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
    return s || raw;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  // Static, self-contained HTML for downloaded study notes (no KaTeX CSS/fonts needed).
  function toExportHtml(text) {
    var raw = String(text == null ? '' : text);
    if (!raw) return '';
    if (!hasAny(raw)) return escapeHtml(raw);
    var host = document.createElement('div');
    renderInto(host, raw, { reveal: false, autolink: true, exportPlain: true });
    try { host.querySelectorAll('[data-tex],[data-plain],[data-display]').forEach(function (el) { el.removeAttribute('data-tex'); el.removeAttribute('data-plain'); el.removeAttribute('data-display'); }); } catch (e) {}
    return host.innerHTML;
  }

  window.ZivoRich = {
    version: '1.0.0',
    hasAny: hasAny,
    hasInline: function (text) { var s = String(text == null ? '' : text); return hasMathToken(s) || hasInlineMarkdown(s) || hasBareTex(s); },
    hasBlock: function (text) { return looksBlockMarkdown(String(text == null ? '' : text)); },
    renderInto: renderInto,
    apply: apply,
    toPlain: toPlain,
    toExportHtml: toExportHtml,
    plainMath: plainMath,
    bareTexToPlain: bareTexToPlain,
    escapeHtml: escapeHtml
  };
  try { window.dispatchEvent(new Event('zivo-rich-ready')); } catch (e) {}
})();
