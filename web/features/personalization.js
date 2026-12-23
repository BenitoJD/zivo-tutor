/* Zivo personalization: study block text alternatives, memory review UI,
   vocabulary language tools, timezone capture and curriculum coverage strips.
   The module is additive: missing globals or endpoints degrade silently. */
(function () {
  'use strict';
  if (window.ZivoPersonalization && window.ZivoPersonalization.__zprInstalled) return;

  var STYLE_ID = 'zpr-personalization-style';
  var TZ_KEY = 'zivo-tz-captured-v1';
  var BULK_UNSUPPORTED_KEY = 'zpr-bulk-mem-unsupported';
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var ALLOWED_LOCALES = {
    'en': 'en', 'en-in': 'en-IN', 'en-us': 'en-US',
    'hi-in': 'hi-IN', 'mr-in': 'mr-IN',
    'es-es': 'es-ES', 'es-mx': 'es-MX', 'ar': 'ar'
  };
  var MEMORY_KINDS = [['fact', 'Fact'], ['preference', 'Preference'], ['goal', 'Goal'], ['identity', 'Identity']];
  var LANG_NAMES = {
    en: 'English', hi: 'Hindi', mr: 'Marathi', es: 'Spanish', ar: 'Arabic',
    fr: 'French', de: 'German', ja: 'Japanese', ko: 'Korean', zh: 'Chinese',
    pt: 'Portuguese', ru: 'Russian', it: 'Italian', bn: 'Bengali', ta: 'Tamil',
    te: 'Telugu', gu: 'Gujarati', kn: 'Kannada', ml: 'Malayalam', pa: 'Punjabi',
    ur: 'Urdu', nl: 'Dutch', tr: 'Turkish', id: 'Indonesian', vi: 'Vietnamese',
    th: 'Thai', pl: 'Polish', sv: 'Swedish', he: 'Hebrew', fa: 'Persian'
  };
  var LANG_ALIASES = {
    en: 'en', eng: 'en', english: 'en',
    hi: 'hi', hin: 'hi', hindi: 'hi', 'हिंदी': 'hi', 'हिन्दी': 'hi',
    mr: 'mr', mar: 'mr', marathi: 'mr', 'मराठी': 'mr',
    es: 'es', spa: 'es', spanish: 'es', espanol: 'es', 'español': 'es', castellano: 'es',
    ar: 'ar', ara: 'ar', arabic: 'ar', 'العربية': 'ar',
    fr: 'fr', fra: 'fr', french: 'fr', francais: 'fr', 'français': 'fr',
    de: 'de', deu: 'de', german: 'de', deutsch: 'de',
    ja: 'ja', jpn: 'ja', japanese: 'ja',
    ko: 'ko', kor: 'ko', korean: 'ko',
    zh: 'zh', zho: 'zh', chinese: 'zh', mandarin: 'zh',
    pt: 'pt', por: 'pt', portuguese: 'pt',
    ru: 'ru', rus: 'ru', russian: 'ru',
    it: 'it', ita: 'it', italian: 'it',
    bn: 'bn', ben: 'bn', bengali: 'bn',
    ta: 'ta', tam: 'ta', tamil: 'ta',
    te: 'te', tel: 'te', telugu: 'te',
    gu: 'gu', guj: 'gu', gujarati: 'gu',
    kn: 'kn', kan: 'kn', kannada: 'kn',
    ml: 'ml', mal: 'ml', malayalam: 'ml',
    pa: 'pa', pan: 'pa', punjabi: 'pa',
    ur: 'ur', urd: 'ur', urdu: 'ur',
    nl: 'nl', dutch: 'nl', tr: 'tr', turkish: 'tr',
    id: 'id', indonesian: 'id', vi: 'vi', vietnamese: 'vi',
    th: 'th', thai: 'th', pl: 'pl', polish: 'pl',
    sv: 'sv', swedish: 'sv', he: 'he', hebrew: 'he', fa: 'fa', persian: 'fa'
  };
  var KNOWN_LANG_ORDER = ['en', 'hi', 'mr', 'es', 'ar'];

  var altSeq = 0;
  var memUi = {
    editingId: 0,
    editDraft: null,
    busyId: 0,
    editBusy: false,
    undo: null,
    undoBusy: false,
    confirmTimers: {},
    bulkBusy: false,
    pauseUnsupported: false
  };
  var vocabUi = {
    langTouched: false,
    selectedLang: '',
    langFilter: 'all',
    saveBusy: false,
    practiceBusy: false
  };
  var tzState = { captured: null, saving: false, status: '' };
  var coverageState = { status: 'idle', promise: null, coverages: [] };
  var pendingFlush = 0;
  var observers = [];

  /* ── Generic helpers ───────────────────────────────────────────────── */
  function makeEl(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }
  function has(obj, key) { return !!obj && Object.prototype.hasOwnProperty.call(obj, key); }
  function byId(id) { try { return document.getElementById(id); } catch (e) { return null; } }
  function toastSafe(msg) {
    try { if (typeof window.toast === 'function') window.toast(String(msg || '')); } catch (e) {}
  }
  function apiJsonSafe(url, opts) {
    try {
      if (typeof window.apiJson === 'function') {
        return Promise.resolve(window.apiJson(url, opts)).catch(function (e) {
          return { ok: false, status: 0, data: {}, error: (e && e.message) ? String(e.message) : 'Request failed' };
        });
      }
      var init = Object.assign({ credentials: 'same-origin' }, opts || {});
      if (!init.headers) init.headers = {};
      if (!init.headers.Accept && !init.headers.accept) init.headers.Accept = 'application/json';
      return fetch(url, init).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          return { ok: !!r.ok && !(d && d.ok === false), status: r.status, data: d || {} };
        });
      }).catch(function (e) {
        return { ok: false, status: 0, data: {}, error: (e && e.message) ? String(e.message) : 'Request failed' };
      });
    } catch (e) {
      return Promise.resolve({ ok: false, status: 0, data: {}, error: (e && e.message) ? String(e.message) : 'Request failed' });
    }
  }
  function apiErrSafe(res, fallback) {
    var msg = res && res.data && res.data.error ? String(res.data.error) : (res && res.error ? String(res.error) : '');
    return (msg || fallback || 'Something went wrong.').slice(0, 240);
  }
  function focusSafe(el) {
    if (!el || !el.focus) return;
    try { el.focus({ preventScroll: true }); } catch (e) { try { el.focus(); } catch (e2) {} }
  }
  function plainText(value) {
    var s = String(value == null ? '' : value);
    try { if (typeof window.richPlain === 'function') return String(window.richPlain(s)); } catch (e) {}
    return s.replace(/\*\*/g, '').replace(/`/g, '');
  }
  function clampLine(value) {
    return plainText(value).replace(/\s+/g, ' ').trim().slice(0, 200);
  }
  function uniqueStrings(list) {
    var seen = {}, out = [];
    (list || []).forEach(function (v) {
      var s = String(v == null ? '' : v);
      if (!s || seen[s]) return;
      seen[s] = 1; out.push(s);
    });
    return out;
  }
  function clampLines(lines, maxLines, maxChars) {
    maxLines = maxLines || 40;
    maxChars = maxChars || 1200;
    var out = [], total = 0;
    (Array.isArray(lines) ? lines : []).forEach(function (raw) {
      if (out.length >= maxLines) return;
      var line = clampLine(raw);
      if (!line) return;
      var sep = out.length ? 1 : 0;
      if (total + sep + line.length > maxChars) {
        var room = maxChars - total - sep;
        if (room > 8) out.push(line.slice(0, room - 3) + '...');
        return;
      }
      out.push(line); total += sep + line.length;
    });
    return out;
  }

  /* ── Study block text alternatives ─────────────────────────────────── */
  function blockTextAlternative(block) {
    var out = { title: '', lines: [], description: '' };
    if (!block || typeof block !== 'object') return out;
    var type = String(block.type || '').toLowerCase();
    if (type !== 'flowchart' && type !== 'mindmap') {
      return out;
    }
    var rawTitle = clampLine(block.title || (type === 'mindmap' ? block.center : '') || '');
    var prefix = type === 'flowchart' ? 'Flowchart' : 'Mind map';
    var title = rawTitle ? prefix + ': ' + rawTitle : prefix;
    var lines = [];
    try {
      if (typeof window.studyBlocksCopyText === 'function') {
        var raw = String(window.studyBlocksCopyText([block]) || '');
        lines = raw ? raw.split(/\r?\n/) : [];
      }
    } catch (e) { lines = []; }
    if (!lines.length) {
      if (type === 'flowchart') {
        if (rawTitle) lines.push(rawTitle);
        var nodes = (Array.isArray(block.nodes) ? block.nodes : []).filter(function (n) { return n && typeof n === 'object' && (n.label || n.id); }).slice(0, 40);
        nodes.forEach(function (n) {
          var label = clampLine(n.label || n.id || '');
          if (label) lines.push(label + (n.detail ? ' (' + clampLine(n.detail) + ')' : ''));
        });
        var names = {};
        nodes.forEach(function (n) { names[String(n.id)] = clampLine(n.label || n.id || ''); });
        var edges = (Array.isArray(block.edges) ? block.edges : []).slice(0, 60);
        edges.forEach(function (edge) {
          if (!edge || typeof edge !== 'object') return;
          var from = names[String(edge.from)], to = names[String(edge.to)];
          if (!from || !to) return;
          lines.push(from + ' -> ' + to + (edge.label ? ' [' + clampLine(edge.label) + ']' : ''));
        });
      } else {
        var center = clampLine(block.center || '');
        if (center) lines.push(center);
        var branches = (Array.isArray(block.branches) ? block.branches : []).filter(function (b) { return b && typeof b === 'object' && b.label; }).slice(0, 12);
        branches.forEach(function (b) {
          var items = (Array.isArray(b.items) ? b.items : []).slice(0, 8).map(clampLine).filter(Boolean);
          lines.push(clampLine(b.label) + (items.length ? ': ' + items.join('; ') : ''));
        });
      }
    }
    lines = clampLines(lines, 40, 1200);
    if (!lines.length) lines = [title];
    out.title = title.slice(0, 200);
    out.lines = lines;
    out.description = clampLines(lines, 40, 1200).join('\n');
    return out;
  }

  function svgTextLines(svg) {
    var raw = [];
    if (svg && svg.querySelectorAll) {
      Array.prototype.forEach.call(svg.querySelectorAll('text'), function (node) {
        var text = clampLine(node.textContent || '');
        if (text) raw.push(text);
      });
    }
    var lines = clampLines(raw, 40, 1200);
    return uniqueStrings(lines).slice(0, 40);
  }

  function addAriaToken(el, attr, id) {
    if (!el || !id) return;
    var tokens = String(el.getAttribute(attr) || '').split(/\s+/).filter(Boolean);
    if (tokens.indexOf(id) < 0) tokens.push(id);
    el.setAttribute(attr, tokens.join(' '));
  }

  function ensureSvgAlt(svg, titleText, descText) {
    if (!svg || svg.nodeType !== 1) return;
    try {
      var title = svg.querySelector('title');
      if (!title) {
        title = document.createElementNS(SVG_NS, 'title');
        svg.insertBefore(title, svg.firstChild || null);
        title.textContent = clampLine(titleText) || 'Diagram';
        title.setAttribute('data-zpr-generated', '1');
      } else if (!String(title.textContent || '').trim()) {
        title.textContent = clampLine(titleText) || 'Diagram';
        title.setAttribute('data-zpr-generated', '1');
      }
      if (!title.id) title.id = 'zpr-alt-title-' + (++altSeq);
      var desc = svg.querySelector('desc');
      if (!desc) {
        desc = document.createElementNS(SVG_NS, 'desc');
        if (title.nextSibling) svg.insertBefore(desc, title.nextSibling);
        else svg.appendChild(desc);
        desc.textContent = clampLines(String(descText || '').split(/\r?\n/), 40, 1200).join('\n') || clampLine(titleText) || 'Diagram';
        desc.setAttribute('data-zpr-generated', '1');
      } else if (!String(desc.textContent || '').trim()) {
        desc.textContent = clampLines(String(descText || '').split(/\r?\n/), 40, 1200).join('\n') || clampLine(titleText) || 'Diagram';
        desc.setAttribute('data-zpr-generated', '1');
      }
      if (!desc.id) desc.id = 'zpr-alt-desc-' + (++altSeq);
      addAriaToken(svg, 'aria-labelledby', title.id);
      addAriaToken(svg, 'aria-describedby', desc.id);
      if (!svg.getAttribute('role')) svg.setAttribute('role', 'img');
    } catch (e) {}
  }

  function appendAltDetails(card, lines, extraClass) {
    if (!card || !card.querySelector) return;
    if (card.querySelector('details.lb-alt')) return;
    var clean = clampLines(lines, 40, 1200);
    if (!clean.length) clean = ['No text description available.'];
    try {
      var details = document.createElement('details');
      details.className = 'lb-alt' + (extraClass ? ' ' + extraClass : '');
      details.dataset.zprAltDetails = '1';
      var summary = document.createElement('summary');
      summary.textContent = 'Read as text';
      details.appendChild(summary);
      var list = document.createElement('ul');
      list.className = 'lb-alt-list';
      clean.forEach(function (line) {
        var li = document.createElement('li');
        li.textContent = line;
        list.appendChild(li);
      });
      details.appendChild(list);
      card.appendChild(details);
    } catch (e) {}
  }

  function nearbySvgTitle(card, svg, fallbackPrefix) {
    var title = '';
    try {
      var ownTitle = svg ? svg.querySelector('title') : null;
      if (ownTitle) title = clampLine(ownTitle.textContent || '');
      if (!title && svg) title = clampLine(svg.getAttribute('aria-label') || '');
      if (!title && card) title = clampLine(card.getAttribute('aria-label') || '');
      if (!title && card) {
        var cap = card.querySelector('.lb-title,.diagram-caption,figcaption,.src-preview');
        if (cap) title = clampLine(cap.textContent || '');
      }
      if (!title && card && card.previousElementSibling) {
        var prev = card.previousElementSibling;
        var tag = String(prev.tagName || '').toUpperCase();
        if (tag === 'P' || tag === 'FIGCAPTION') {
          var candidate = clampLine(prev.textContent || '');
          if (candidate && candidate.length <= 160) title = candidate;
        }
      }
    } catch (e) {}
    if (!title) title = fallbackPrefix || 'Diagram';
    return title.slice(0, 200);
  }

  function enhanceSvgCard(card, block) {
    if (!card || card.nodeType !== 1 || card.dataset.zprAlt === '1') return;
    var isStudySvg = !!card.querySelector('.lb-svg-wrap');
    if (!isStudySvg && card.classList.contains('diagram-pending')) return;
    var svg = card.querySelector('.lb-svg-wrap svg') || card.querySelector('svg');
    if (!svg) return;
    var type = String(card.dataset.blockType || '').toLowerCase();
    var alt = block ? blockTextAlternative(block) : null;
    if (type !== 'flowchart' && type !== 'mindmap') {
      if (card.classList.contains('lb-flowchart-card')) type = 'flowchart';
      else if (card.classList.contains('lb-mindmap-card')) type = 'mindmap';
      else type = 'diagram';
    }
    var title = '', lines = [];
    if (alt && alt.lines.length) {
      title = alt.title;
      lines = alt.lines;
    } else if (type === 'flowchart' || type === 'mindmap') {
      var lbTitle = '';
      var head = card.querySelector('.lb-title');
      if (head) lbTitle = clampLine(head.textContent || '');
      title = (type === 'flowchart' ? 'Flowchart' : 'Mind map') + (lbTitle ? ': ' + lbTitle : '');
      var rawLines = svgTextLines(svg);
      lines = rawLines.length ? rawLines : [title];
      if (lbTitle && lines.length && lines[0] !== lbTitle) lines.unshift(lbTitle);
    } else {
      title = nearbySvgTitle(card, svg, 'Diagram');
      var rawDiagram = svgTextLines(svg);
      lines = rawDiagram.length ? rawDiagram : [title];
    }
    lines = clampLines(lines, 40, 1200);
    if (!lines.length) lines = [title || 'Diagram'];
    var desc = clampLines(lines, 40, 1200).join('\n');
    ensureSvgAlt(svg, title || 'Diagram', desc);
    appendAltDetails(card, lines, type === 'diagram' ? 'zpr-diagram-alt' : '');
    card.dataset.zprAlt = '1';
    var wrap = card.querySelector('.lb-svg-wrap');
    if (wrap) wrap.dataset.zprAlt = '1';
  }

  function enhanceStudyBlocksElement(root, blocks) {
    if (!root || !root.querySelectorAll) return;
    var cards = root.querySelectorAll('.lb-card');
    Array.prototype.forEach.call(cards, function (card) {
      if (card.dataset.zprAlt === '1') return;
      if (!card.querySelector('.lb-svg-wrap')) return;
      var idx = Number(card.dataset.blockIndex);
      var block = (Array.isArray(blocks) && idx >= 0 && blocks[idx]) ? blocks[idx] : null;
      enhanceSvgCard(card, block);
    });
    enhanceStudySurfaces(root);
  }

  function enhanceStudySurfaces(root) {
    if (!root) root = document;
    if (!root.querySelectorAll && !root.querySelector) return;
    try {
      var cards = root.querySelectorAll('.lb-card,.study-block');
      Array.prototype.forEach.call(cards, function (card) {
        if (card.querySelector('.lb-svg-wrap') && card.dataset.zprAlt !== '1') enhanceSvgCard(card, null);
      });
    } catch (e) {}
    try {
      var wraps = root.querySelectorAll('.lb-svg-wrap');
      Array.prototype.forEach.call(wraps, function (wrap) {
        if (wrap.dataset.zprAlt === '1' || (wrap.closest && wrap.closest('.lb-card'))) return;
        var host = (wrap.closest && wrap.closest('.study-block,.diagram-card')) || wrap.parentElement;
        if (host && host.nodeType === 1 && host.dataset.zprAlt !== '1') enhanceSvgCard(host, null);
      });
    } catch (e) {}
    try {
      var diagrams = root.querySelectorAll('.diagram-card');
      Array.prototype.forEach.call(diagrams, function (card) {
        if (card.dataset.zprAlt === '1' || card.classList.contains('diagram-pending')) return;
        if (card.querySelector('svg')) enhanceSvgCard(card, null);
      });
    } catch (e) {}
  }

  /* ── Memory review UI ──────────────────────────────────────────────── */
  function getMemoriesArray() {
    try {
      if (typeof learnerMemories !== 'undefined' && Array.isArray(learnerMemories)) return learnerMemories;
    } catch (e) {}
    return null;
  }
  function setMemoriesArray(list) {
    try {
      if (typeof learnerMemories !== 'undefined') {
        learnerMemories = Array.isArray(list) ? list : [];
        return true;
      }
    } catch (e) {}
    return false;
  }
  function findMemory(id) {
    var arr = getMemoriesArray() || [];
    var num = Number(id);
    for (var i = 0; i < arr.length; i++) {
      if (arr[i] && Number(arr[i].id) === num) return arr[i];
    }
    return null;
  }
  function findProfileMemoryCard(host) {
    if (!host) return null;
    var cards = host.querySelectorAll('.pg-card');
    for (var i = 0; i < cards.length; i++) {
      var title = cards[i].querySelector('.pg-card-title');
      var txt = title ? String(title.textContent || '').replace(/\s+/g, ' ').trim().toLowerCase() : '';
      if (txt === 'saved memories') return cards[i];
    }
    return null;
  }
  function rerenderProfile() {
    try {
      if (typeof window.renderProfilePage === 'function') { window.renderProfilePage(); return; }
    } catch (e) {}
    try { enhanceProfileMemories(); } catch (e) {}
  }
  function syncProfileSettingsSafe() {
    try { if (typeof window.syncProfileSettings === 'function') window.syncProfileSettings(true); } catch (e) {}
  }
  function syncProfilePromptSafe() {
    try { if (typeof window.renderProfilePrompt === 'function') window.renderProfilePrompt(); } catch (e) {}
  }

  function clearUndoToast() {
    if (memUi.undo) {
      if (memUi.undo.timer) { try { clearTimeout(memUi.undo.timer); } catch (e) {} }
      var prev = memUi.undo.el;
      if (prev && prev.parentNode) prev.parentNode.removeChild(prev);
      memUi.undo = null;
    }
    var old = byId('zprUndoToast');
    if (old && old.parentNode) old.parentNode.removeChild(old);
  }

  function undoMemoryDelete() {
    var rec = memUi.undo;
    if (!rec || memUi.undoBusy) return;
    if (!rec.memory || !rec.memory.text) { clearUndoToast(); return; }
    memUi.undoBusy = true;
    var btn = rec.btn;
    if (btn) { btn.disabled = true; btn.textContent = 'Restoring...'; }
    apiJsonSafe('/api/memories', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: rec.memory.text, kind: rec.memory.kind || 'fact' })
    }).then(function (res) {
      memUi.undoBusy = false;
      if (res && res.ok) {
        var arr = (getMemoriesArray() || []).slice();
        var d = res.data || {};
        if (Array.isArray(d.memories)) setMemoriesArray(d.memories);
        else if (d.memory && d.memory.id) setMemoriesArray(arr.concat([d.memory]));
        clearUndoToast();
        toastSafe('Memory restored.');
        syncProfileSettingsSafe();
        syncProfilePromptSafe();
        rerenderProfile();
      } else {
        if (rec.textEl) rec.textEl.textContent = 'Could not restore memory.';
        if (btn) { btn.disabled = false; btn.textContent = 'Undo'; }
        toastSafe(apiErrSafe(res, 'Could not restore that memory.'));
      }
    }).catch(function () {
      memUi.undoBusy = false;
      if (btn) { btn.disabled = false; btn.textContent = 'Undo'; }
      toastSafe('Could not restore that memory.');
    });
  }

  function showUndoToast(memory) {
    clearUndoToast();
    try {
      var el = makeEl('div', 'zpr-undo-toast');
      el.id = 'zprUndoToast';
      el.setAttribute('role', 'status');
      el.setAttribute('aria-live', 'polite');
      var text = makeEl('span', 'zpr-undo-toast-text', 'Memory removed.');
      el.appendChild(text);
      var btn = makeEl('button', 'zpr-btn', 'Undo');
      btn.type = 'button';
      btn.setAttribute('aria-label', 'Undo delete of memory: ' + String(memory.text || '').slice(0, 60));
      el.appendChild(btn);
      document.body.appendChild(el);
      var rec = { memory: memory, el: el, textEl: text, btn: btn, timer: 0 };
      rec.timer = setTimeout(function () {
        if (memUi.undo === rec) clearUndoToast();
      }, 6000);
      memUi.undo = rec;
      btn.addEventListener('click', undoMemoryDelete);
    } catch (e) {}
  }

  function finishMemoryDelete(memory, btn) {
    var id = Number(memory.id);
    var arr = (getMemoriesArray() || []).slice();
    var idx = -1;
    for (var i = 0; i < arr.length; i++) if (arr[i] && Number(arr[i].id) === id) { idx = i; break; }
    if (idx >= 0) arr.splice(idx, 1);
    setMemoriesArray(arr);
    if (memUi.editingId === id) closeMemoryEdit();
    showUndoToast({ id: memory.id, text: memory.text, kind: memory.kind || 'fact' });
    syncProfileSettingsSafe();
    syncProfilePromptSafe();
    rerenderProfile();
    if (btn && btn.isConnected) btn.disabled = false;
  }

  function deleteMemory(memory, btn) {
    if (!memory || !memory.id || memUi.busyId) return;
    var id = Number(memory.id);
    memUi.busyId = id;
    if (btn) { btn.disabled = true; btn.textContent = 'Removing...'; }
    apiJsonSafe('/api/memories/' + encodeURIComponent(String(id)), { method: 'DELETE' }).then(function (res) {
      memUi.busyId = 0;
      if (res && res.ok) {
        if (res.data && Array.isArray(res.data.memories)) {
          setMemoriesArray(res.data.memories);
          if (memUi.editingId === id) closeMemoryEdit();
          showUndoToast({ id: memory.id, text: memory.text, kind: memory.kind || 'fact' });
          syncProfileSettingsSafe();
          syncProfilePromptSafe();
          rerenderProfile();
        } else {
          finishMemoryDelete(memory, btn);
        }
        return;
      }
      if (res && res.status === 404) {
        finishMemoryDelete({ id: memory.id, text: memory.text, kind: memory.kind || 'fact' }, null);
        return;
      }
      if (btn) { btn.disabled = false; btn.textContent = 'Remove'; btn.dataset.zprConfirm = '0'; }
      toastSafe(apiErrSafe(res, 'Could not delete that memory.'));
    }).catch(function () {
      memUi.busyId = 0;
      if (btn) { btn.disabled = false; btn.textContent = 'Remove'; btn.dataset.zprConfirm = '0'; }
      toastSafe('Could not delete that memory.');
    });
  }

  function requestMemoryDelete(memory, btn) {
    if (!memory || !memory.id || memUi.busyId) return;
    if (btn.dataset.zprConfirm !== '1') {
      btn.dataset.zprConfirm = '1';
      btn.textContent = 'Delete?';
      btn.setAttribute('aria-label', 'Confirm delete memory: ' + String(memory.text || '').slice(0, 60));
      var key = String(memory.id);
      if (memUi.confirmTimers[key]) { try { clearTimeout(memUi.confirmTimers[key]); } catch (e) {} }
      memUi.confirmTimers[key] = setTimeout(function () {
        delete memUi.confirmTimers[key];
        if (btn.isConnected && btn.dataset.zprConfirm === '1') {
          btn.dataset.zprConfirm = '0';
          btn.textContent = 'Remove';
          btn.setAttribute('aria-label', 'Delete memory: ' + String(memory.text || '').slice(0, 60));
        }
      }, 2800);
      return;
    }
    if (memUi.confirmTimers[String(memory.id)]) {
      try { clearTimeout(memUi.confirmTimers[String(memory.id)]); } catch (e) {}
      delete memUi.confirmTimers[String(memory.id)];
    }
    btn.dataset.zprConfirm = '0';
    deleteMemory(memory, btn);
  }

  function closeMemoryEdit(id) {
    if (id !== undefined && id !== null && Number(memUi.editingId) !== Number(id)) return;
    memUi.editingId = 0;
    memUi.editDraft = null;
    try {
      Array.prototype.forEach.call(document.querySelectorAll('.zpr-mem-edit'), function (form) {
        if (form && form.parentNode) form.parentNode.removeChild(form);
      });
    } catch (e) {}
  }

  function toggleMemoryPaused(memory, btn) {
    if (!memory || !memory.id || memUi.busyId) return;
    if (memUi.pauseUnsupported || !has(memory, 'paused')) return;
    var id = Number(memory.id);
    var next = !memory.paused;
    memUi.busyId = id;
    if (btn) { btn.disabled = true; btn.textContent = next ? 'Pausing...' : 'Resuming...'; }
    apiJsonSafe('/api/memories/' + encodeURIComponent(String(id)), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paused: next })
    }).then(function (res) {
      memUi.busyId = 0;
      if (!res || !res.ok) {
        if (btn) { btn.disabled = false; btn.textContent = next ? 'Pause' : 'Resume'; }
        toastSafe(apiErrSafe(res, 'Could not update that memory.'));
        return;
      }
      var d = res.data || {};
      var serverMem = d.memory && typeof d.memory === 'object' ? d.memory : null;
      if (serverMem && !has(serverMem, 'paused')) {
        memUi.pauseUnsupported = true;
        toastSafe('Memory pause is not available on this workspace yet.');
        rerenderProfile();
        return;
      }
      if (serverMem && has(serverMem, 'paused') && !!serverMem.paused !== next) {
        memUi.pauseUnsupported = true;
        toastSafe('Memory pause is not available on this workspace yet.');
        rerenderProfile();
        return;
      }
      if (Array.isArray(d.memories)) setMemoriesArray(d.memories);
      else {
        var arr = (getMemoriesArray() || []).slice();
        for (var i = 0; i < arr.length; i++) {
          if (arr[i] && Number(arr[i].id) === id) arr[i] = Object.assign({}, arr[i], { paused: next }, serverMem || {});
        }
        setMemoriesArray(arr);
      }
      toastSafe(next ? 'Memory paused.' : 'Memory resumed.');
      syncProfileSettingsSafe();
      syncProfilePromptSafe();
      rerenderProfile();
    }).catch(function () {
      memUi.busyId = 0;
      if (btn) { btn.disabled = false; btn.textContent = next ? 'Pause' : 'Resume'; }
      toastSafe('Could not update that memory.');
    });
  }

  function saveMemoryEdit(id) {
    if (memUi.editBusy) return;
    var form = document.querySelector('.zpr-mem-edit[data-zpr-mem-edit="' + String(id) + '"]');
    if (!form) return;
    var input = form.querySelector('input');
    var sel = form.querySelector('select');
    var status = form.querySelector('.zpr-edit-status');
    var text = String(input ? input.value : '').replace(/\s+/g, ' ').trim();
    var kind = String(sel ? sel.value : 'fact').toLowerCase();
    if (MEMORY_KINDS.every(function (pair) { return pair[0] !== kind; })) kind = 'fact';
    if (!text) {
      if (status) { status.textContent = 'Type something to remember first.'; status.classList.add('is-error'); }
      focusSafe(input);
      return;
    }
    memUi.editBusy = true;
    var saveBtn = form.querySelector('[data-zpr-edit-action="save"]');
    var cancelBtn = form.querySelector('[data-zpr-edit-action="cancel"]');
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = 'Saving...'; }
    if (cancelBtn) cancelBtn.disabled = true;
    if (input) input.disabled = true;
    if (sel) sel.disabled = true;
    if (status) { status.textContent = 'Saving...'; status.classList.remove('is-error'); }
    apiJsonSafe('/api/memories/' + encodeURIComponent(String(id)), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: text, kind: kind })
    }).then(function (res) {
      memUi.editBusy = false;
      if (!res || !res.ok) {
        var msg = apiErrSafe(res, 'Could not save that memory.');
        if (res && res.status === 404) {
          closeMemoryEdit(id);
          var arr = (getMemoriesArray() || []).filter(function (m) { return !m || Number(m.id) !== Number(id); });
          setMemoriesArray(arr);
          syncProfileSettingsSafe();
          syncProfilePromptSafe();
          rerenderProfile();
        } else {
          if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = 'Save'; }
          if (cancelBtn) cancelBtn.disabled = false;
          if (input) input.disabled = false;
          if (sel) sel.disabled = false;
          if (status) { status.textContent = msg; status.classList.add('is-error'); }
        }
        return;
      }
      var d = res.data || {};
      if (Array.isArray(d.memories)) setMemoriesArray(d.memories);
      else {
        var arr = (getMemoriesArray() || []).slice();
        for (var i = 0; i < arr.length; i++) {
          if (arr[i] && Number(arr[i].id) === Number(id)) arr[i] = Object.assign({}, arr[i], { text: text, kind: kind }, d.memory || {});
        }
        setMemoriesArray(arr);
      }
      closeMemoryEdit(id);
      toastSafe('Memory updated.');
      syncProfileSettingsSafe();
      syncProfilePromptSafe();
      rerenderProfile();
    }).catch(function () {
      memUi.editBusy = false;
      if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = 'Save'; }
      if (cancelBtn) cancelBtn.disabled = false;
      if (input) input.disabled = false;
      if (sel) sel.disabled = false;
      if (status) { status.textContent = 'Could not save that memory.'; status.classList.add('is-error'); }
    });
  }

  function renderMemoryEditForm() {
    if (!memUi.editingId) return;
    var id = Number(memUi.editingId);
    var memory = findMemory(id);
    if (!memory) { closeMemoryEdit(); return; }
    var host = byId('pageProfile');
    if (!host) return;
    var row = host.querySelector('.pp-memory-row[data-zpr-mem-id="' + String(id) + '"]');
    if (!row) return;
    if (host.querySelector('.zpr-mem-edit[data-zpr-mem-edit="' + String(id) + '"]')) return;
    Array.prototype.forEach.call(host.querySelectorAll('.zpr-mem-edit'), function (form) {
      if (form && form.dataset.zprMemEdit !== String(id) && form.parentNode) form.parentNode.removeChild(form);
    });
    var draft = (memUi.editDraft && Number(memUi.editDraft.id) === id) ? memUi.editDraft : {
      id: id, text: String(memory.text || ''), kind: String(memory.kind || 'fact')
    };
    var form = makeEl('div', 'zpr-mem-edit');
    form.dataset.zprMemEdit = String(id);
    form.setAttribute('role', 'group');
    form.setAttribute('aria-label', 'Edit saved memory');
    var f1 = makeEl('label', 'zpr-edit-field');
    f1.appendChild(makeEl('span', '', 'Memory text'));
    var input = document.createElement('input');
    input.type = 'text'; input.className = 'zpr-input'; input.maxLength = 240;
    input.value = draft.text || '';
    input.setAttribute('aria-label', 'Edit memory text');
    input.autocomplete = 'off';
    f1.appendChild(input);
    form.appendChild(f1);
    var f2 = makeEl('label', 'zpr-edit-field');
    f2.appendChild(makeEl('span', '', 'Kind'));
    var sel = document.createElement('select');
    sel.className = 'zpr-select';
    sel.setAttribute('aria-label', 'Memory kind');
    MEMORY_KINDS.forEach(function (pair) {
      var opt = document.createElement('option');
      opt.value = pair[0]; opt.textContent = pair[1];
      sel.appendChild(opt);
    });
    sel.value = MEMORY_KINDS.some(function (p) { return p[0] === draft.kind; }) ? draft.kind : 'fact';
    f2.appendChild(sel);
    form.appendChild(f2);
    var actions = makeEl('div', 'zpr-edit-actions');
    var save = makeEl('button', 'zpr-btn is-primary', 'Save');
    save.type = 'button'; save.dataset.zprEditAction = 'save';
    var cancel = makeEl('button', 'zpr-btn', 'Cancel');
    cancel.type = 'button'; cancel.dataset.zprEditAction = 'cancel';
    var status = makeEl('span', 'zpr-inline-status zpr-edit-status', '');
    status.setAttribute('role', 'status');
    actions.append(save, cancel, status);
    form.appendChild(actions);
    input.addEventListener('input', function () {
      memUi.editDraft = { id: id, text: input.value, kind: sel.value };
    });
    sel.addEventListener('change', function () {
      memUi.editDraft = { id: id, text: input.value, kind: sel.value };
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); saveMemoryEdit(id); }
      else if (e.key === 'Escape') { e.preventDefault(); closeMemoryEdit(id); }
    });
    sel.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); closeMemoryEdit(id); }
    });
    save.addEventListener('click', function () { saveMemoryEdit(id); });
    cancel.addEventListener('click', function () { closeMemoryEdit(id); });
    if (row.parentNode) row.parentNode.insertBefore(form, row.nextSibling);
    focusSafe(input);
    try { if (input.setSelectionRange) input.setSelectionRange(input.value.length, input.value.length); } catch (e) {}
  }

  function performBulkForget(btn, status) {
    if (memUi.bulkBusy) return;
    memUi.bulkBusy = true;
    if (btn) { btn.disabled = true; btn.textContent = 'Forgetting...'; }
    apiJsonSafe('/api/memories', { method: 'DELETE' }).then(function (res) {
      memUi.bulkBusy = false;
      if (res && res.ok) {
        clearUndoToast();
        var d = res.data || {};
        setMemoriesArray(Array.isArray(d.memories) ? d.memories : []);
        closeMemoryEdit();
        toastSafe('All memories forgotten.');
        syncProfileSettingsSafe();
        syncProfilePromptSafe();
        rerenderProfile();
        return;
      }
      if (res && (res.status === 404 || res.status === 405 || res.status === 501)) {
        try { sessionStorage.setItem(BULK_UNSUPPORTED_KEY, '1'); } catch (e) {}
        var row = byId('zprBulkMemRow');
        if (row && row.parentNode) row.parentNode.removeChild(row);
        toastSafe('Forget all memories is not available on this workspace yet.');
        return;
      }
      if (btn) { btn.disabled = false; btn.textContent = 'Forget all memories'; btn.dataset.zprConfirm = '0'; }
      if (status) { status.textContent = apiErrSafe(res, 'Could not forget memories.'); status.classList.add('is-error'); }
    }).catch(function () {
      memUi.bulkBusy = false;
      if (btn) { btn.disabled = false; btn.textContent = 'Forget all memories'; btn.dataset.zprConfirm = '0'; }
      if (status) { status.textContent = 'Could not forget memories.'; status.classList.add('is-error'); }
    });
  }

  function requestBulkForget(btn, status) {
    if (!btn || memUi.bulkBusy) return;
    if (btn.dataset.zprConfirm !== '1') {
      btn.dataset.zprConfirm = '1';
      btn.textContent = 'Confirm forget all';
      btn.setAttribute('aria-label', 'Confirm forget all memories');
      if (status) { status.textContent = 'This removes every saved memory. Click again to confirm.'; status.classList.remove('is-error'); }
      var timer = setTimeout(function () {
        if (btn.isConnected && btn.dataset.zprConfirm === '1' && !memUi.bulkBusy) {
          btn.dataset.zprConfirm = '0';
          btn.textContent = 'Forget all memories';
          btn.setAttribute('aria-label', 'Forget all memories');
          if (status) status.textContent = '';
        }
      }, 3200);
      btn.__zprConfirmTimer = timer;
      return;
    }
    if (btn.__zprConfirmTimer) { try { clearTimeout(btn.__zprConfirmTimer); } catch (e) {} btn.__zprConfirmTimer = 0; }
    btn.dataset.zprConfirm = '0';
    performBulkForget(btn, status);
  }

  function ensureBulkForgetRow(card, hasMemories) {
    if (!card) return;
    var existing = card.querySelector('#zprBulkMemRow');
    if (!hasMemories) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    var unsupported = false;
    try { unsupported = sessionStorage.getItem(BULK_UNSUPPORTED_KEY) === '1'; } catch (e) {}
    if (unsupported) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    if (existing) return;
    var row = makeEl('div', 'zpr-mem-bulk-row');
    row.id = 'zprBulkMemRow';
    var btn = makeEl('button', 'zpr-btn is-danger', 'Forget all memories');
    btn.type = 'button';
    btn.id = 'zprForgetAllMemories';
    btn.setAttribute('aria-label', 'Forget all memories');
    var status = makeEl('span', 'zpr-inline-status', '');
    status.id = 'zprBulkStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    btn.addEventListener('click', function () { requestBulkForget(btn, status); });
    row.append(btn, status);
    card.appendChild(row);
  }

  function memoryRowText(row) {
    var wrap = row ? row.querySelector('.pp-memory-text') : null;
    if (!wrap) return '';
    var clone = wrap.cloneNode(true);
    Array.prototype.forEach.call(clone.querySelectorAll('.p-memory-meta,.pp-memory-meta,.zpr-mem-badge'), function (n) {
      if (n && n.parentNode) n.parentNode.removeChild(n);
    });
    return String(clone.textContent || '').replace(/\s+/g, ' ').trim();
  }

  function makeMemoryActionBtn(label, action, ariaLabel) {
    var btn = makeEl('button', 'pg-btn is-sm zpr-mem-action', label);
    btn.type = 'button';
    btn.dataset.zprMemAction = action;
    btn.setAttribute('aria-label', ariaLabel || label);
    return btn;
  }

  function enhanceMemoryRow(row, memory) {
    if (!row || !memory) return;
    var id = Number(memory.id);
    row.dataset.zprMemId = String(id);
    var txt = row.querySelector('.pp-memory-text');
    if (txt) {
      var sourceBadge = txt.querySelector('.zpr-mem-badge[data-zpr-badge="source"]');
      if (!sourceBadge) {
        sourceBadge = makeEl('span', 'zpr-mem-badge', memory.source === 'manual' ? 'Added by you' : 'From chat');
        sourceBadge.dataset.zprBadge = 'source';
        sourceBadge.title = memory.source === 'manual' ? 'Added by you in this workspace' : 'Saved by Zivo from a chat';
        txt.appendChild(sourceBadge);
      }
      var pausedBadge = txt.querySelector('.zpr-mem-badge[data-zpr-badge="paused"]');
      if (memory.paused === true) {
        if (!pausedBadge) {
          pausedBadge = makeEl('span', 'zpr-mem-badge is-paused', 'Paused');
          pausedBadge.dataset.zprBadge = 'paused';
          txt.appendChild(pausedBadge);
        }
      } else if (pausedBadge && pausedBadge.parentNode) {
        pausedBadge.parentNode.removeChild(pausedBadge);
      }
    }
    var side = row.querySelector('.pr-row-side');
    if (!side) {
      side = makeEl('div', 'pr-row-side');
      row.appendChild(side);
    }
    var removeBtn = side.querySelector('[data-zpr-mem-action="remove"]');
    if (!removeBtn) {
      var old = null;
      Array.prototype.slice.call(side.querySelectorAll('button')).forEach(function (b) {
        if (old || b.dataset.zprMemAction) return;
        if (/^(remove|delete\??)$/i.test(String(b.textContent || '').trim())) old = b;
      });
      if (old) {
        removeBtn = makeMemoryActionBtn('Remove', 'remove', 'Delete memory: ' + String(memory.text || '').slice(0, 60));
        removeBtn.classList.add('is-danger');
        old.parentNode.replaceChild(removeBtn, old);
      } else {
        removeBtn = makeMemoryActionBtn('Remove', 'remove', 'Delete memory: ' + String(memory.text || '').slice(0, 60));
        removeBtn.classList.add('is-danger');
        side.appendChild(removeBtn);
      }
      removeBtn.addEventListener('click', function () {
        var latest = findMemory(id) || memory;
        requestMemoryDelete(latest, removeBtn);
      });
    } else {
      removeBtn.setAttribute('aria-label', 'Delete memory: ' + String(memory.text || '').slice(0, 60));
    }
    var editBtn = side.querySelector('[data-zpr-mem-action="edit"]');
    if (!editBtn) {
      editBtn = makeMemoryActionBtn('Edit', 'edit', 'Edit memory: ' + String(memory.text || '').slice(0, 60));
      editBtn.setAttribute('aria-pressed', memUi.editingId === id ? 'true' : 'false');
      side.insertBefore(editBtn, removeBtn);
      editBtn.addEventListener('click', function () {
        memUi.editingId = id;
        memUi.editDraft = {
          id: id,
          text: String((findMemory(id) || memory).text || ''),
          kind: String((findMemory(id) || memory).kind || 'fact')
        };
        renderMemoryEditForm();
      });
    } else {
      editBtn.setAttribute('aria-pressed', memUi.editingId === id ? 'true' : 'false');
    }
    var supportsPaused = has(memory, 'paused') && !memUi.pauseUnsupported;
    var pauseBtn = side.querySelector('[data-zpr-mem-action="pause"]');
    if (supportsPaused) {
      if (!pauseBtn) {
        pauseBtn = makeMemoryActionBtn(memory.paused ? 'Resume' : 'Pause', 'pause', (memory.paused ? 'Resume' : 'Pause') + ' memory: ' + String(memory.text || '').slice(0, 60));
        side.insertBefore(pauseBtn, removeBtn);
        pauseBtn.addEventListener('click', function () {
          var latest = findMemory(id) || memory;
          toggleMemoryPaused(latest, pauseBtn);
        });
      } else {
        var lbl = memory.paused ? 'Resume' : 'Pause';
        if (pauseBtn.textContent !== lbl) pauseBtn.textContent = lbl;
        var nextAria = lbl + ' memory: ' + String(memory.text || '').slice(0, 60);
        if (pauseBtn.getAttribute('aria-label') !== nextAria) pauseBtn.setAttribute('aria-label', nextAria);
      }
      if (pauseBtn.previousElementSibling !== editBtn) side.insertBefore(pauseBtn, removeBtn);
      if (pauseBtn.hidden) pauseBtn.hidden = false;
    } else if (pauseBtn && pauseBtn.parentNode) {
      pauseBtn.parentNode.removeChild(pauseBtn);
    }
  }

  function enhanceProfileMemories() {
    var host = byId('pageProfile');
    if (!host) return;
    var memories = getMemoriesArray();
    if (!memories) return;
    var card = findProfileMemoryCard(host);
    if (!card) return;
    var rows = Array.prototype.slice.call(card.querySelectorAll('.pp-memory-row'));
    var used = {};
    rows.forEach(function (row, index) {
      var existingId = Number(row.dataset.zprMemId);
      var memory = null;
      if (existingId) memory = findMemory(existingId);
      if (!memory) {
        var rowText = memoryRowText(row);
        for (var i = 0; i < memories.length; i++) {
          if (used[i] || !memories[i]) continue;
          if (String(memories[i].text || '').replace(/\s+/g, ' ').trim() === rowText) {
            memory = memories[i]; used[i] = true; break;
          }
        }
      }
      if (!memory && memories[index] && !used[index]) {
        var fallbackText = memoryRowText(row);
        var fb = String(memories[index].text || '').replace(/\s+/g, ' ').trim();
        if (!fallbackText || fallbackText === fb || rows.length === memories.length) {
          memory = memories[index]; used[index] = true;
        }
      }
      if (memory) enhanceMemoryRow(row, memory);
    });
    ensureBulkForgetRow(card, memories.length > 0);
    if (memUi.editingId) {
      if (findMemory(memUi.editingId)) renderMemoryEditForm();
      else closeMemoryEdit();
    }
  }

  /* ── Vocabulary UI ─────────────────────────────────────────────────── */
  function getVocabPageState() {
    try {
      if (typeof vocabPageState !== 'undefined' && vocabPageState && typeof vocabPageState === 'object') return vocabPageState;
    } catch (e) {}
    return null;
  }
  function mapLanguageName(raw) {
    var s = String(raw == null ? '' : raw).trim().toLowerCase();
    if (!s) return '';
    if (LANG_ALIASES[s]) return LANG_ALIASES[s];
    var head = s.split(/[^a-z\u0900-\u097F\u0600-\u06FF]+/).filter(Boolean)[0] || '';
    if (head && LANG_ALIASES[head]) return LANG_ALIASES[head];
    var base = s.split(/[-_]/)[0];
    if (base && LANG_ALIASES[base]) return LANG_ALIASES[base];
    return '';
  }
  function normalizeLangCode(code) {
    var c = String(code == null ? 'en' : code).trim().toLowerCase().replace(/[^a-z0-9-]/g, '').slice(0, 12);
    return c || 'en';
  }
  function languageLabel(code) {
    var c = normalizeLangCode(code);
    return LANG_NAMES[c] || c.toUpperCase();
  }
  function profileTargetLanguage() {
    try {
      var lp = (typeof learnerProfile !== 'undefined' && learnerProfile) ? learnerProfile : null;
      if (!lp) return '';
      var prefs = (lp.prefs && typeof lp.prefs === 'object') ? lp.prefs : {};
      return mapLanguageName(lp.target_language || prefs.target_language || '');
    } catch (e) { return ''; }
  }
  function defaultVocabLanguage() {
    return profileTargetLanguage() || 'en';
  }
  function detectScriptLanguage(term) {
    var s = String(term || '');
    if (/[\u0900-\u097F]/.test(s)) return 'hi';
    if (/[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/.test(s)) return 'ar';
    if (/[A-Za-z\u00C0-\u024F]/.test(s)) return 'en';
    return '';
  }
  function vocabEntries() {
    var st = getVocabPageState();
    return st && Array.isArray(st.entries) ? st.entries : [];
  }
  function langSort(a, b) {
    var ia = KNOWN_LANG_ORDER.indexOf(a), ib = KNOWN_LANG_ORDER.indexOf(b);
    if (ia >= 0 || ib >= 0) {
      if (ia < 0) return 1;
      if (ib < 0) return -1;
      return ia - ib;
    }
    return a.localeCompare(b);
  }
  function ensureVocabLanguageSelect(form) {
    var target = defaultVocabLanguage();
    var existing = document.getElementById('zprVocabLangSelect');
    if (existing) {
      if (!existing.value) existing.value = target;
      return existing;
    }
    var codes = ['en', 'hi', 'mr', 'es', 'ar', target, vocabUi.selectedLang];
    vocabEntries().forEach(function (entry) {
      if (entry && entry.language) codes.push(normalizeLangCode(entry.language));
    });
    codes = uniqueStrings(codes.map(normalizeLangCode)).sort(langSort);
    if (codes.indexOf('en') < 0) codes.unshift('en');
    var field = makeEl('label', 'zpr-vocab-lang-field');
    field.appendChild(makeEl('span', '', 'Language'));
    var sel = document.createElement('select');
    sel.id = 'zprVocabLangSelect';
    sel.className = 'zpr-select';
    sel.setAttribute('aria-label', 'Vocabulary language');
    codes.forEach(function (code) {
      var opt = document.createElement('option');
      opt.value = code; opt.textContent = languageLabel(code);
      sel.appendChild(opt);
    });
    var initial = (vocabUi.langTouched && vocabUi.selectedLang && codes.indexOf(vocabUi.selectedLang) >= 0)
      ? vocabUi.selectedLang : (codes.indexOf(target) >= 0 ? target : 'en');
    sel.value = initial;
    vocabUi.selectedLang = initial;
    sel.addEventListener('change', function () {
      vocabUi.langTouched = true;
      vocabUi.selectedLang = normalizeLangCode(sel.value);
    });
    field.appendChild(sel);
    form.appendChild(field);
    return sel;
  }
  function bindVocabInputs(host) {
    var termInp = byId('vpTermInput');
    var meanInp = byId('vpMeaningInput');
    if (!termInp || !meanInp) return;
    if (termInp.dataset.zprLangBound !== '1') {
      termInp.dataset.zprLangBound = '1';
      termInp.addEventListener('input', function () {
        var sel = byId('zprVocabLangSelect');
        if (!sel || vocabUi.langTouched) return;
        var lang = detectScriptLanguage(termInp.value);
        if (!lang) return;
        var hasOption = false;
        for (var i = 0; i < sel.options.length; i++) if (sel.options[i].value === lang) { hasOption = true; break; }
        if (hasOption) {
          sel.value = lang;
          vocabUi.selectedLang = lang;
        }
      });
    }
    [termInp, meanInp].forEach(function (inp) {
      if (!inp || inp.dataset.zprEnterBound === '1') return;
      inp.dataset.zprEnterBound = '1';
      inp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
          e.preventDefault();
          e.stopImmediatePropagation();
          saveVocabWithLanguage();
        }
      }, true);
    });
  }
  function bindVocabSaveButton() {
    var btn = byId('vpSave');
    if (!btn || btn.dataset.zprSaveBound === '1') return;
    var clone = btn.cloneNode(true);
    clone.dataset.zprSaveBound = '1';
    clone.addEventListener('click', function (e) {
      e.preventDefault();
      saveVocabWithLanguage();
    });
    if (btn.parentNode) btn.parentNode.replaceChild(clone, btn);
  }
  function setVocabStatus(msg, isError) {
    var el = byId('vpStatus');
    if (!el) return;
    el.hidden = !msg;
    el.textContent = msg || '';
    el.className = 'pr-status' + (isError ? ' is-error' : (msg ? ' is-ok' : ''));
  }
  function rerenderVocab() {
    try {
      if (typeof window.renderVocabularyPage === 'function') { window.renderVocabularyPage(); return true; }
    } catch (e) {}
    try {
      if (typeof window.renderVocabularyPageList === 'function') { window.renderVocabularyPageList(); return true; }
    } catch (e) {}
    return false;
  }
  function saveVocabWithLanguage() {
    if (vocabUi.saveBusy) return;
    var st = getVocabPageState();
    if (st && st.saving) return;
    var termInp = byId('vpTermInput'), meanInp = byId('vpMeaningInput'), langSel = byId('zprVocabLangSelect');
    var term = String(termInp ? termInp.value : '').trim();
    var meaning = String(meanInp ? meanInp.value : '').trim();
    var lang = langSel && langSel.value ? normalizeLangCode(langSel.value) : (detectScriptLanguage(term) || defaultVocabLanguage());
    if (!term) {
      if (st) { st.status = 'Give the word or phrase first.'; rerenderVocab(); }
      else setVocabStatus('Give the word or phrase first.', true);
      focusSafe(byId('vpTermInput'));
      return;
    }
    vocabUi.saveBusy = true;
    vocabUi.selectedLang = lang;
    if (st) {
      st.saving = true; st.status = '';
      rerenderVocab();
    } else {
      var btn = byId('vpSave');
      if (btn) { btn.disabled = true; btn.textContent = 'Saving...'; }
    }
    apiJsonSafe('/api/vocab', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ term: term, meaning: meaning, language: lang, source: 'manual', push_review: false })
    }).then(function (res) {
      vocabUi.saveBusy = false;
      if (st) {
        st.saving = false;
        if (!res || !res.ok) {
          st.status = apiErrSafe(res, 'Could not save that word.');
          rerenderVocab();
          return;
        }
        st.status = 'Saved "' + term + '".';
        toastSafe('Saved "' + term + '" to vocabulary');
        if (typeof window.loadVocabularyPage === 'function') window.loadVocabularyPage(true);
        else rerenderVocab();
      } else {
        var btn = byId('vpSave');
        if (btn) { btn.disabled = false; btn.textContent = 'Save word'; }
        if (!res || !res.ok) { setVocabStatus(apiErrSafe(res, 'Could not save that word.'), true); return; }
        toastSafe('Saved "' + term + '" to vocabulary');
        if (typeof window.loadVocabularyPage === 'function') window.loadVocabularyPage(true);
        else rerenderVocab();
      }
    }).catch(function () {
      vocabUi.saveBusy = false;
      if (st) {
        st.saving = false;
        st.status = 'Could not save that word.';
        rerenderVocab();
      } else {
        var btn = byId('vpSave');
        if (btn) { btn.disabled = false; btn.textContent = 'Save word'; }
        setVocabStatus('Could not save that word.', true);
      }
    });
  }
  function updateVocabChips(filters) {
    if (!filters) return;
    var entries = vocabEntries();
    var counts = {}, total = 0;
    entries.forEach(function (entry) {
      if (!entry) return;
      total++;
      var lang = normalizeLangCode(entry.language || 'en');
      counts[lang] = (counts[lang] || 0) + 1;
    });
    var codes = Object.keys(counts);
    var target = profileTargetLanguage();
    if (target) codes.push(target);
    if (vocabUi.langFilter && vocabUi.langFilter !== 'all') codes.push(vocabUi.langFilter);
    if (vocabUi.selectedLang) codes.push(vocabUi.selectedLang);
    codes = uniqueStrings(codes.map(normalizeLangCode)).sort(langSort);
    var sig = total + '|' + codes.map(function (c) { return c + ':' + (counts[c] || 0); }).join(',');
    if (filters.dataset.zprSig === sig) {
      Array.prototype.forEach.call(filters.querySelectorAll('.zpr-chip'), function (chip) {
        var on = chip.dataset.zprLang === vocabUi.langFilter;
        chip.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      return;
    }
    filters.dataset.zprSig = sig;
    filters.textContent = '';
    filters.appendChild(makeEl('span', 'zpr-vocab-filters-label', 'Language'));
    function addChip(code, label, count) {
      var chip = makeEl('button', 'zpr-chip', label + (count !== null ? ' (' + count + ')' : ''));
      chip.type = 'button';
      chip.dataset.zprLang = code;
      chip.setAttribute('aria-pressed', code === vocabUi.langFilter ? 'true' : 'false');
      chip.addEventListener('click', function () {
        vocabUi.langFilter = code;
        Array.prototype.forEach.call(filters.querySelectorAll('.zpr-chip'), function (c) {
          c.setAttribute('aria-pressed', c.dataset.zprLang === code ? 'true' : 'false');
        });
        applyVocabLanguageFilter();
      });
      filters.appendChild(chip);
    }
    addChip('all', 'All', total);
    codes.forEach(function (code) { addChip(code, languageLabel(code), counts[code] || 0); });
    if (vocabUi.langFilter !== 'all' && !filters.querySelector('.zpr-chip[data-zpr-lang="' + vocabUi.langFilter + '"]')) {
      addChip(vocabUi.langFilter, languageLabel(vocabUi.langFilter), counts[vocabUi.langFilter] || 0);
    }
  }
  function ensureVocabFilters() {
    var list = byId('vpList');
    if (!list) return;
    var card = list.closest ? list.closest('.pg-card') : null;
    if (!card) return;
    var filters = byId('zprVocabFilters');
    if (!filters) {
      filters = makeEl('div', 'zpr-vocab-filters');
      filters.id = 'zprVocabFilters';
      filters.setAttribute('role', 'group');
      filters.setAttribute('aria-label', 'Filter vocabulary by language');
      var toolbar = card.querySelector('.ex-toolbar');
      if (toolbar && toolbar.parentNode === card) card.insertBefore(filters, toolbar);
      else card.insertBefore(filters, list);
      var note = byId('zprVocabFilterEmpty');
      if (!note) {
        note = makeEl('p', 'zpr-vocab-filter-note', '');
        note.id = 'zprVocabFilterEmpty';
        note.hidden = true;
        note.setAttribute('role', 'status');
        note.setAttribute('aria-live', 'polite');
        if (list.parentNode === card) card.insertBefore(note, list);
        else card.appendChild(note);
      }
    }
    updateVocabChips(filters);
  }
  function applyVocabLanguageFilter() {
    var list = byId('vpList');
    if (!list) return;
    var filter = vocabUi.langFilter || 'all';
    var st = getVocabPageState();
    var expected = null;
    if (st && Array.isArray(st.entries)) {
      var q = String(st.query || '').trim().toLowerCase();
      expected = st.entries.filter(function (entry) {
        if (!entry) return false;
        if (st.dueOnly && !entry.due) return false;
        if (!q) return true;
        return (String(entry.term || '') + ' ' + String(entry.meaning || '') + ' ' + String(entry.source || '') + ' ' + String(entry.language || '')).toLowerCase().indexOf(q) >= 0;
      });
    }
    var rows = Array.prototype.slice.call(list.querySelectorAll('.vocab-page-row'));
    var visible = 0;
    rows.forEach(function (row, i) {
      if (expected && expected[i]) row.dataset.zprLang = normalizeLangCode(expected[i].language || 'en');
      else if (!row.dataset.zprLang) row.dataset.zprLang = 'en';
      var lang = normalizeLangCode(row.dataset.zprLang);
      var on = filter === 'all' || lang === filter;
      row.hidden = !on;
      if (on) visible++;
    });
    var note = byId('zprVocabFilterEmpty');
    if (note) {
      if (rows.length > 0 && visible === 0) {
        var noteText = 'No saved words in ' + languageLabel(filter) + ' yet. Choose All to see every language.';
        if (note.hidden) note.hidden = false;
        if (note.textContent !== noteText) note.textContent = noteText;
      } else {
        if (!note.hidden) note.hidden = true;
        if (note.textContent !== '') note.textContent = '';
      }
    }
  }
  function ensureVocabPracticeButton() {
    var form = document.querySelector('#pageVocabulary .vocab-page-form');
    if (!form) return;
    var card = form.closest ? form.closest('.pg-card') : null;
    if (!card) return;
    var actions = card.querySelector('.pr-actions');
    if (!actions) return;
    if (byId('zprVocabPracticeDue')) return;
    var btn = makeEl('button', 'pg-btn is-sm zpr-action-btn', 'Practice due words with Zivo');
    btn.type = 'button';
    btn.id = 'zprVocabPracticeDue';
    btn.title = 'Adds up to 12 due words to the message box without sending';
    btn.setAttribute('aria-label', 'Practice due words with Zivo');
    btn.addEventListener('click', practiceDueVocab);
    var status = byId('vpStatus');
    if (status && status.parentNode === actions) actions.insertBefore(btn, status);
    else actions.appendChild(btn);
  }
  function setPracticeBusy(busy, label) {
    vocabUi.practiceBusy = busy;
    var btn = byId('zprVocabPracticeDue');
    if (!btn) return;
    btn.disabled = !!busy;
    btn.textContent = label || 'Practice due words with Zivo';
  }
  function vocabNote(msg, isError) {
    var st = getVocabPageState();
    if (st) {
      st.status = msg || '';
      if (typeof window.renderVocabularyPageList === 'function') {
        // Keep the status line updated without rebuilding the add form.
        var el = byId('vpStatus');
        if (el) setVocabStatus(msg || '', !!isError);
      }
      return;
    }
    setVocabStatus(msg || '', !!isError);
  }
  function prefillComposerText(text) {
    var prompt = String(text || '').slice(0, 2000);
    if (!prompt) return false;
    try {
      if (typeof window.startTutorPrompt === 'function') {
        window.startTutorPrompt(prompt);
        return true;
      }
    } catch (e) {}
    try { if (typeof window.navigatePage === 'function') window.navigatePage('tutor', { noFocus: true, keepScroll: true }); } catch (e) {}
    var inp = byId('input');
    if (!inp) return false;
    inp.value = prompt;
    try { inp.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    focusSafe(inp);
    return true;
  }
  function practiceTermsFromEntries(entries, langFilter) {
    var seen = {}, out = [];
    (Array.isArray(entries) ? entries : []).forEach(function (entry) {
      if (!entry) return;
      var due = entry.due === true || entry.due === 1 || entry.due === '1' || entry.due === 'true';
      if (!due) return;
      if (langFilter && langFilter !== 'all' && normalizeLangCode(entry.language || 'en') !== normalizeLangCode(langFilter)) return;
      var term = String(entry.term || '').replace(/\s+/g, ' ').trim();
      if (!term) return;
      var key = term.toLowerCase();
      if (seen[key]) return;
      seen[key] = 1;
      out.push(term);
    });
    return out.slice(0, 12);
  }
  function finishVocabPractice(terms) {
    var text = 'Help me practice these due vocabulary words: ' + terms.join(', ') + '. Ask me one at a time and correct my answers.';
    var ok = prefillComposerText(text);
    if (ok) {
      setVocabStatus('Added ' + terms.length + ' due ' + (terms.length === 1 ? 'word' : 'words') + ' to the message box. Not sent yet.', false);
      toastSafe('Due words added to the message box');
    } else {
      setVocabStatus('Could not find the message box. Open Tutor and try again.', true);
    }
  }
  function practiceDueVocab() {
    if (vocabUi.practiceBusy) return;
    var filter = vocabUi.langFilter && vocabUi.langFilter !== 'all' ? normalizeLangCode(vocabUi.langFilter) : '';
    var terms = practiceTermsFromEntries(vocabEntries(), filter);
    if (terms.length) {
      finishVocabPractice(terms);
      return;
    }
    setPracticeBusy(true, 'Finding due words...');
    var url = '/api/vocab?due=1' + (filter ? '&language=' + encodeURIComponent(filter) : '');
    apiJsonSafe(url).then(function (res) {
      if (!res || !res.ok) {
        setPracticeBusy(false, 'Practice due words with Zivo');
        setVocabStatus(apiErrSafe(res, 'Could not check due words right now.'), true);
        return;
      }
      var entries = (res.data && Array.isArray(res.data.entries)) ? res.data.entries : [];
      entries = entries.map(function (e) { return Object.assign({}, e, { due: true }); });
      var found = practiceTermsFromEntries(entries, filter);
      setPracticeBusy(false, 'Practice due words with Zivo');
      if (!found.length) {
        setVocabStatus(filter ? ('No due words in ' + languageLabel(filter) + ' right now.') : 'No due words right now.', false);
        return;
      }
      finishVocabPractice(found);
    }).catch(function () {
      setPracticeBusy(false, 'Practice due words with Zivo');
      setVocabStatus('Could not check due words right now.', true);
    });
  }
  function updateVocabDefaultLanguage() {
    if (vocabUi.langTouched) return;
    var sel = byId('zprVocabLangSelect');
    if (!sel) return;
    var target = defaultVocabLanguage();
    if (!target) return;
    var exists = false;
    for (var i = 0; i < sel.options.length; i++) if (sel.options[i].value === target) { exists = true; break; }
    if (!exists) {
      var opt = document.createElement('option');
      opt.value = target; opt.textContent = languageLabel(target);
      sel.appendChild(opt);
    }
    sel.value = target;
    vocabUi.selectedLang = target;
  }
  function enhanceVocabularyPage() {
    var host = byId('pageVocabulary');
    if (!host) return;
    var form = host.querySelector('.vocab-page-form');
    if (!form) return;
    ensureVocabLanguageSelect(form);
    bindVocabInputs(host);
    bindVocabSaveButton();
    ensureVocabPracticeButton();
    if (byId('vpList')) {
      ensureVocabFilters();
      applyVocabLanguageFilter();
    }
  }

  /* ── Timezone and locale capture ───────────────────────────────────── */
  function cleanTimezone(raw) {
    var tz = String(raw == null ? '' : raw).trim().slice(0, 64);
    if (!tz || !/^[A-Za-z][A-Za-z0-9_+\-/]{0,63}$/.test(tz) || tz.indexOf('..') >= 0 || tz.indexOf('//') >= 0) return '';
    try { new Intl.DateTimeFormat('en', { timeZone: tz }); } catch (e) { return ''; }
    return tz;
  }
  function cleanLocale(raw) {
    var s = String(raw == null ? '' : raw).trim().replace(/_/g, '-').toLowerCase();
    if (!s) return 'en';
    if (ALLOWED_LOCALES[s]) return ALLOWED_LOCALES[s];
    var base = s.split('-')[0];
    if (base === 'en') return 'en';
    if (base === 'hi') return 'hi-IN';
    if (base === 'mr') return 'mr-IN';
    if (base === 'es') return 'es-ES';
    if (base === 'ar') return 'ar';
    return 'en';
  }
  function browserTimezone() {
    try {
      var tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      return cleanTimezone(tz) || 'UTC';
    } catch (e) { return 'UTC'; }
  }
  function browserLocale() {
    try {
      var opt = Intl.DateTimeFormat().resolvedOptions();
      return cleanLocale(opt && opt.locale ? opt.locale : (navigator && navigator.language ? navigator.language : 'en'));
    } catch (e) { return 'en'; }
  }
  function readCapturedTimezone() {
    try {
      var raw = localStorage.getItem(TZ_KEY);
      if (!raw) return null;
      var parsed = null;
      try { parsed = JSON.parse(raw); } catch (e) { parsed = null; }
      if (parsed && typeof parsed === 'object') {
        var tz = cleanTimezone(parsed.timezone || parsed.tz || '');
        if (!tz) return null;
        var obj = {
          timezone: tz,
          locale: cleanLocale(parsed.locale || 'en'),
          captured_at: parsed.captured_at || null,
          synced: !!parsed.synced
        };
        return obj;
      }
      var plainTz = cleanTimezone(raw);
      if (!plainTz) return null;
      return { timezone: plainTz, locale: 'en', captured_at: null, synced: false };
    } catch (e) { return null; }
  }
  function writeCapturedTimezone(tz, locale, synced) {
    var obj = {
      timezone: cleanTimezone(tz) || 'UTC',
      locale: cleanLocale(locale),
      captured_at: new Date().toISOString(),
      synced: !!synced
    };
    try { localStorage.setItem(TZ_KEY, JSON.stringify(obj)); } catch (e) {}
    tzState.captured = obj;
    return obj;
  }
  function persistTimezonePrefs(tz, locale) {
    try {
      return fetch('/api/profile', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({ prefs: { timezone: tz, locale: locale } })
      }).then(function (r) {
        if (!r || !r.ok) return false;
        return r.json().catch(function () { return {}; }).then(function (d) { return !!(d && d.ok); });
      }).catch(function () { return false; });
    } catch (e) {}
    return Promise.resolve(false);
  }
  function updateTimezoneRow() {
    var val = byId('zprTzValue');
    var st = byId('zprTzStatus');
    var cap = tzState.captured || {};
    if (val) {
      var nextVal = (cap.timezone || 'UTC') + ' · ' + (cap.locale || 'en');
      if (val.textContent !== nextVal) val.textContent = nextVal;
    }
    if (st && tzState.status && st.textContent !== tzState.status) st.textContent = tzState.status;
  }
  function setTimezoneStatus(text) {
    tzState.status = text || '';
    var st = byId('zprTzStatus');
    if (st && st.textContent !== tzState.status) st.textContent = tzState.status;
  }
  function ensureTimezoneRow(card) {
    card = card || byId('languageCard');
    if (!card) return;
    if (card.querySelector('[data-zpr-tz-row]')) { updateTimezoneRow(); return; }
    var cap = tzState.captured || readCapturedTimezone() || { timezone: browserTimezone(), locale: browserLocale() };
    tzState.captured = cap;
    var row = makeEl('div', 'zpr-tz-row');
    row.dataset.zprTzRow = '1';
    row.setAttribute('role', 'group');
    row.setAttribute('aria-label', 'Time zone and locale');
    var head = makeEl('div', 'zpr-tz-head');
    head.appendChild(makeEl('span', 'zpr-tz-label', 'Time zone and locale'));
    var st = makeEl('span', 'zpr-tz-status', '');
    st.id = 'zprTzStatus';
    st.setAttribute('role', 'status');
    st.setAttribute('aria-live', 'polite');
    head.appendChild(st);
    row.appendChild(head);
    var val = makeEl('div', 'zpr-tz-value', '');
    val.id = 'zprTzValue';
    row.appendChild(val);
    var actions = makeEl('div', 'zpr-tz-actions');
    var btn = makeEl('button', 'zpr-btn', 'Refresh from browser');
    btn.type = 'button'; btn.id = 'zprTzRefresh';
    btn.setAttribute('aria-label', 'Refresh time zone and locale from this browser');
    var note = makeEl('span', 'zpr-tz-note', 'Used for local dates, digests and reminders.');
    actions.append(btn, note);
    row.appendChild(actions);
    btn.addEventListener('click', refreshTimezoneFromBrowser);
    card.appendChild(row);
    var capNow = tzState.captured || cap;
    val.textContent = (capNow.timezone || 'UTC') + ' · ' + (capNow.locale || 'en');
    if (tzState.status) st.textContent = tzState.status;
  }
  function refreshTimezoneFromBrowser() {
    if (tzState.saving) return;
    var btn = byId('zprTzRefresh');
    if (btn) btn.disabled = true;
    var tz = browserTimezone();
    var locale = browserLocale();
    writeCapturedTimezone(tz, locale, false);
    updateTimezoneRow();
    setTimezoneStatus('Saving...');
    tzState.saving = true;
    persistTimezonePrefs(tz, locale).then(function (ok) {
      tzState.saving = false;
      if (btn) btn.disabled = false;
      if (ok) {
        writeCapturedTimezone(tz, locale, true);
        updateTimezoneRow();
        setTimezoneStatus('Saved to your profile.');
        toastSafe('Time zone and locale saved.');
      } else {
        setTimezoneStatus('Saved on this device.');
        toastSafe('Time zone saved on this device.');
      }
    }).catch(function () {
      tzState.saving = false;
      if (btn) btn.disabled = false;
      setTimezoneStatus('Saved on this device.');
    });
  }
  function initTimezoneCapture() {
    var existing = readCapturedTimezone();
    if (existing) {
      tzState.captured = existing;
      return;
    }
    var tz = browserTimezone();
    var locale = browserLocale();
    writeCapturedTimezone(tz, locale, false);
    setTimezoneStatus('Saving time zone...');
    persistTimezonePrefs(tz, locale).then(function (ok) {
      var cap = tzState.captured || readCapturedTimezone() || { timezone: tz, locale: locale };
      if (ok) {
        try {
          var next = Object.assign({}, cap, { synced: true });
          localStorage.setItem(TZ_KEY, JSON.stringify(next));
          tzState.captured = next;
        } catch (e) {}
        setTimezoneStatus('Saved to your profile.');
      } else {
        setTimezoneStatus('Saved on this device.');
      }
      updateTimezoneRow();
    }).catch(function () {
      setTimezoneStatus('Saved on this device.');
      updateTimezoneRow();
    });
  }
  function enhanceSettingsTimezone() {
    var card = byId('languageCard');
    if (!card) return;
    ensureTimezoneRow(card);
  }

  /* ── Curriculum coverage strips ───────────────────────────────────── */
  function numOrNull(v) {
    if (v === null || v === undefined || v === '') return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }
  function topicName(t) {
    if (t === null || t === undefined) return '';
    if (typeof t === 'string' || typeof t === 'number') return String(t).trim();
    if (typeof t === 'object') {
      var v = t.title || t.name || t.label || t.topic || t.code || t.id || '';
      return String(v).trim();
    }
    return '';
  }
  function topicCovered(t) {
    if (!t || typeof t !== 'object') return false;
    if (t.covered === true || t.covered === 1) return true;
    var st = String(t.status || t.state || '').toLowerCase();
    return st === 'covered' || st === 'done' || st === 'complete' || st === 'completed';
  }
  function normalizeCoverage(raw, fallback) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    fallback = fallback || {};
    var topics = Array.isArray(raw.topics) ? raw.topics : (Array.isArray(raw.topic_coverage) ? raw.topic_coverage : []);
    var total = numOrNull(raw.total);
    if (total === null) total = numOrNull(raw.total_topics);
    if (total === null) total = numOrNull(raw.topic_count);
    if (total === null) total = numOrNull(raw.count);
    if (total === null && topics.length) total = topics.length;
    if (total === null || total <= 0) return null;
    var covered = numOrNull(raw.covered);
    if (covered === null) covered = numOrNull(raw.covered_count);
    if (covered === null) covered = numOrNull(raw.covered_topics);
    if (covered === null) covered = numOrNull(raw.matched);
    if (covered === null && topics.length) {
      covered = topics.filter(topicCovered).length;
    }
    if (covered === null) covered = 0;
    covered = Math.max(0, Math.min(total, covered));
    var percent = numOrNull(raw.percent);
    if (percent === null) percent = numOrNull(raw.percent_covered);
    if (percent === null) percent = numOrNull(raw.coverage_percent);
    if (percent === null) percent = Math.round((covered / total) * 100);
    percent = Math.max(0, Math.min(100, percent));
    var currentRaw = raw.current !== undefined && raw.current !== null ? raw.current : (raw.current_topic !== undefined ? raw.current_topic : null);
    if (currentRaw === null) {
      for (var i = 0; i < topics.length; i++) {
        var t = topics[i];
        if (t && (t.current === true || t.is_current === true || String(t.status || '') === 'current')) { currentRaw = t; break; }
      }
    }
    var nextRaw = raw.next !== undefined && raw.next !== null ? raw.next : (raw.next_topic !== undefined ? raw.next_topic : (raw.next_uncovered !== undefined ? raw.next_uncovered : null));
    if (nextRaw === null) {
      for (var j = 0; j < topics.length; j++) {
        var t2 = topics[j];
        if (!t2 || typeof t2 !== 'object') continue;
        if (topicCovered(t2)) continue;
        if (t2.next === true || t2.is_next === true || String(t2.status || '') === 'next' || String(t2.status || '') === 'uncovered') { nextRaw = t2; break; }
      }
    }
    var goalId = raw.goal_space_id !== undefined && raw.goal_space_id !== null ? raw.goal_space_id : fallback.goal_space_id;
    var goalName = raw.goal_name || raw.goal || fallback.goal_name || fallback.name || '';
    var subject = raw.subject || raw.curriculum_subject || fallback.curriculum_subject || '';
    var grade = raw.grade !== undefined && raw.grade !== null ? raw.grade : (raw.curriculum_grade !== undefined ? raw.curriculum_grade : fallback.curriculum_grade);
    var packId = raw.pack_id || raw.pack || raw.curriculum_pack || fallback.curriculum_pack || '';
    var title = raw.pack_title || raw.curriculum_title || raw.title || '';
    if (!title) {
      var bits = [];
      if (subject) bits.push(String(subject));
      if (grade !== undefined && grade !== null && grade !== '') bits.push(String(grade));
      title = bits.length ? bits.join(' ') : (packId ? String(packId) : 'Curriculum');
    }
    return {
      goal_space_id: goalId,
      goal_name: String(goalName || '').trim(),
      pack_id: String(packId || '').trim(),
      title: String(title || '').trim(),
      subject: String(subject || '').trim(),
      grade: (grade === undefined || grade === null) ? '' : String(grade).trim(),
      total: total,
      covered: covered,
      percent: percent,
      current: topicName(currentRaw),
      next: topicName(nextRaw),
      topics: topics.slice(0, 40)
    };
  }
  function coverageKey(c) {
    if (!c) return '';
    return [c.goal_space_id == null ? '' : String(c.goal_space_id), c.pack_id, c.subject, c.grade, c.title].join('|');
  }
  function dedupeCoverages(list) {
    var seen = {}, out = [];
    (Array.isArray(list) ? list : []).forEach(function (c) {
      if (!c) return;
      var key = coverageKey(c);
      if (seen[key]) return;
      seen[key] = 1; out.push(c);
    });
    return out;
  }
  function coveragesFromGoalSpaces(list) {
    var out = [];
    (Array.isArray(list) ? list : []).forEach(function (g) {
      if (!g || typeof g !== 'object') return;
      var fb = {
        goal_space_id: g.id !== undefined ? g.id : g.goal_space_id,
        goal_name: g.name || g.title || '',
        curriculum_pack: g.curriculum_pack || '',
        curriculum_subject: g.curriculum_subject || '',
        curriculum_grade: g.curriculum_grade || ''
      };
      var cov = normalizeCoverage(g.coverage, fb) ||
        normalizeCoverage(g.curriculum_coverage, fb) ||
        (g.curriculum ? normalizeCoverage(g.curriculum.coverage, fb) : null);
      if (!cov && (g.curriculum_pack || g.curriculum_subject || Array.isArray(g.curriculum_topics))) {
        var topics = Array.isArray(g.curriculum_topics) ? g.curriculum_topics : [];
        if (topics.length) {
          cov = normalizeCoverage({
            total: topics.length,
            covered: g.curriculum_covered !== undefined ? g.curriculum_covered : undefined,
            topics: topics,
            pack_id: g.curriculum_pack,
            subject: g.curriculum_subject,
            grade: g.curriculum_grade
          }, fb);
        }
      }
      if (cov) out.push(cov);
    });
    return dedupeCoverages(out);
  }
  function collectCoverageValue(val, fallback, out) {
    if (!val) return;
    if (Array.isArray(val)) {
      val.forEach(function (item) { collectCoverageValue(item, fallback, out); });
      return;
    }
    if (typeof val !== 'object') return;
    var cov = normalizeCoverage(val, fallback);
    if (cov) out.push(cov);
  }
  function coveragesFromPayload(data) {
    var out = [];
    if (!data || typeof data !== 'object') return out;
    var fb = {
      goal_space_id: data.goal_space_id !== undefined ? data.goal_space_id : (data.goal_space && data.goal_space.id),
      goal_name: data.goal_name || (data.goal_space && data.goal_space.name) || ''
    };
    if (data.coverage) collectCoverageValue(data.coverage, fb, out);
    if (data.curriculum_coverage) collectCoverageValue(data.curriculum_coverage, fb, out);
    if (data.weekly_coverage) collectCoverageValue(data.weekly_coverage, fb, out);
    if (data.goal_space && typeof data.goal_space === 'object' && data.goal_space.coverage) {
      collectCoverageValue(data.goal_space.coverage, Object.assign({}, fb, {
        goal_space_id: data.goal_space.id, goal_name: data.goal_space.name || ''
      }), out);
    }
    [data.weekly_review, data.review, data.weekly].forEach(function (nested) {
      if (!nested || typeof nested !== 'object') return;
      if (nested.coverage) collectCoverageValue(nested.coverage, fb, out);
      if (nested.curriculum_coverage) collectCoverageValue(nested.curriculum_coverage, fb, out);
    });
    if (Array.isArray(data.coverages)) collectCoverageValue(data.coverages, {}, out);
    if (Array.isArray(data.goal_spaces)) out = out.concat(coveragesFromGoalSpaces(data.goal_spaces));
    if (Array.isArray(data.spaces)) out = out.concat(coveragesFromGoalSpaces(data.spaces));
    if (data.curriculum && typeof data.curriculum === 'object') {
      collectCoverageValue(data.curriculum.coverage, fb, out);
      collectCoverageValue(data.curriculum.coverages, fb, out);
    }
    if (Array.isArray(data.packs)) {
      data.packs.forEach(function (pack) {
        if (!pack || typeof pack !== 'object') return;
        var pfb = Object.assign({}, fb, {
          curriculum_pack: pack.pack_id || pack.id || '',
          curriculum_subject: pack.subject || '',
          curriculum_grade: pack.grade || ''
        });
        collectCoverageValue(pack.coverage, pfb, out);
      });
    }
    if (data.coverage_by_goal_space && typeof data.coverage_by_goal_space === 'object') {
      Object.keys(data.coverage_by_goal_space).forEach(function (gid) {
        collectCoverageValue(data.coverage_by_goal_space[gid], { goal_space_id: gid }, out);
      });
    }
    return dedupeCoverages(out);
  }
  function globalCoverages() {
    var out = [];
    var goals = null;
    try { if (typeof goalSpaces !== 'undefined' && Array.isArray(goalSpaces)) goals = goalSpaces; } catch (e) {}
    if (goals) out = out.concat(coveragesFromGoalSpaces(goals));
    if (coverageState.coverages.length) out = out.concat(coverageState.coverages);
    try {
      if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.weekly) {
        out = out.concat(coveragesFromPayload(progressExtras.weekly));
      }
    } catch (e) {}
    return dedupeCoverages(out);
  }
  function fetchCoverageData() {
    if (coverageState.promise) return coverageState.promise;
    coverageState.status = 'loading';
    var pGoals = apiJsonSafe('/api/goal_spaces');
    var pCurr = apiJsonSafe('/api/curriculum');
    coverageState.promise = Promise.all([pGoals, pCurr]).then(function (pair) {
      var out = [];
      if (pair[0] && pair[0].ok && pair[0].data && Array.isArray(pair[0].data.goal_spaces)) {
        out = out.concat(coveragesFromGoalSpaces(pair[0].data.goal_spaces));
      }
      if (pair[1] && pair[1].ok) out = out.concat(coveragesFromPayload(pair[1].data));
      coverageState.coverages = dedupeCoverages(out);
      coverageState.status = 'done';
      coverageState.promise = null;
      try { enhanceProgressCoverage(); } catch (e) {}
      return coverageState.coverages;
    }).catch(function () {
      coverageState.status = 'done';
      coverageState.promise = null;
      coverageState.coverages = [];
      try { enhanceProgressCoverage(); } catch (e) {}
      return [];
    });
    return coverageState.promise;
  }
  function coverageSignature(covs) {
    return (covs || []).map(function (c) {
      return [c.goal_space_id, c.goal_name, c.pack_id, c.title, c.total, c.covered, c.percent, c.current, c.next].join(':');
    }).join('|');
  }
  function buildCoverageRows(covs) {
    var list = makeEl('div', 'zpr-cov-list');
    (covs || []).slice(0, 3).forEach(function (c) {
      var row = makeEl('div', 'zpr-cov-row');
      var top = makeEl('div', 'zpr-cov-top');
      var left = makeEl('div', '');
      left.appendChild(makeEl('b', '', c.goal_name || c.title || 'Curriculum'));
      var bits = [];
      if (c.title && c.title !== c.goal_name) bits.push(c.title);
      else if (c.subject) bits.push(c.subject);
      if (c.grade) bits.push('Grade ' + c.grade);
      if (bits.length) left.appendChild(makeEl('span', 'zpr-cov-meta', bits.join(' · ')));
      top.appendChild(left);
      top.appendChild(makeEl('span', 'zpr-cov-meta', c.covered + ' of ' + c.total + ' topics · ' + c.percent + '%'));
      row.appendChild(top);
      var meter = makeEl('div', 'zpr-cov-meter');
      meter.setAttribute('role', 'img');
      meter.setAttribute('aria-label', c.covered + ' of ' + c.total + ' topics covered, ' + c.percent + ' percent');
      var fill = makeEl('span', 'zpr-cov-fill');
      fill.style.width = String(c.percent) + '%';
      meter.appendChild(fill);
      row.appendChild(meter);
      var details = [];
      if (c.current) details.push('Current: ' + c.current);
      if (c.next) details.push('Next uncovered: ' + c.next);
      if (details.length) row.appendChild(makeEl('div', 'zpr-cov-detail', details.join(' · ')));
      list.appendChild(row);
    });
    return list;
  }
  function buildCoverageStrip(covs, compact) {
    var wrap = makeEl(compact ? 'div' : 'section', compact ? 'zpr-coverage-weekly' : 'pg-card zpr-coverage-strip');
    wrap.dataset.zprCovSig = coverageSignature(covs);
    if (compact) wrap.dataset.zprWeeklyCoverage = '1';
    else wrap.dataset.zprProgressCoverage = '1';
    wrap.setAttribute('aria-label', 'Curriculum coverage');
    var head = makeEl('div', 'zpr-cov-head');
    var title = makeEl(compact ? 'div' : 'h2', compact ? 'zpr-cov-title' : 'zpr-cov-title', 'Curriculum coverage');
    head.appendChild(title);
    head.appendChild(makeEl('span', 'zpr-cov-sub', compact ? 'Selected goal coverage' : 'Matched from review items, question bank and vocabulary.'));
    wrap.appendChild(head);
    wrap.appendChild(buildCoverageRows(covs));
    return wrap;
  }
  function selectedWeeklyCoverages(weeklyData) {
    var weeklyCovs = weeklyData ? coveragesFromPayload(weeklyData) : [];
    var all = globalCoverages();
    var gid = '';
    try {
      var sel = byId('weeklyGoalSelect');
      if (sel && sel.value) gid = String(sel.value);
    } catch (e) {}
    if (!gid) {
      try { if (typeof progressExtras !== 'undefined' && progressExtras && progressExtras.weeklyGoalId) gid = String(progressExtras.weeklyGoalId); } catch (e) {}
    }
    if (!gid && weeklyData && weeklyData.review && weeklyData.review.goal_space_id !== undefined && weeklyData.review.goal_space_id !== null) {
      gid = String(weeklyData.review.goal_space_id);
    }
    if (!gid && weeklyData && weeklyData.goal_space_id !== undefined && weeklyData.goal_space_id !== null) {
      gid = String(weeklyData.goal_space_id);
    }
    if (gid) {
      var scoped = weeklyCovs.filter(function (c) { return c.goal_space_id !== undefined && c.goal_space_id !== null && String(c.goal_space_id) === gid; });
      if (scoped.length) return scoped;
      scoped = all.filter(function (c) { return c.goal_space_id !== undefined && c.goal_space_id !== null && String(c.goal_space_id) === gid; });
      if (scoped.length) return scoped;
      if (weeklyCovs.length) return weeklyCovs;
      return [];
    }
    return weeklyCovs.length ? weeklyCovs : all;
  }
  function enhanceWeeklyCoverageCard(card) {
    if (!card || card.nodeType !== 1) card = byId('weeklyReviewCard');
    if (!card) return;
    var weeklyData = null;
    try { if (typeof progressExtras !== 'undefined' && progressExtras) weeklyData = progressExtras.weekly || null; } catch (e) {}
    var covs = selectedWeeklyCoverages(weeklyData);
    var existing = card.querySelector('[data-zpr-weekly-coverage]');
    if (!covs.length) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    covs = covs.slice(0, 2);
    var sig = coverageSignature(covs);
    if (existing && existing.dataset.zprCovSig === sig) return;
    var strip = buildCoverageStrip(covs, true);
    if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    var grid = card.querySelector('.weekly-grid');
    if (grid && grid.parentNode === card) card.insertBefore(strip, grid);
    else {
      var sub = card.querySelector('.pg-card-sub');
      if (sub && sub.nextSibling) card.insertBefore(strip, sub.nextSibling);
      else card.appendChild(strip);
    }
  }
  function enhanceProgressCoverage() {
    var host = byId('pageProgress');
    if (!host) return;
    var active = !!(document.body && document.body.dataset.page === 'progress');
    if (active && coverageState.status === 'idle') fetchCoverageData();
    var covs = globalCoverages();
    var existing = host.querySelector('[data-zpr-progress-coverage]');
    if (!covs.length) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    } else {
      var sig = coverageSignature(covs);
      if (!existing || existing.dataset.zprCovSig !== sig) {
        var strip = buildCoverageStrip(covs.slice(0, 3), false);
        if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
        var anchor = host.querySelector('#progressExtrasRow') || host.querySelector('.pg-stats');
        if (anchor && anchor.parentNode === host) {
          anchor.parentNode.insertBefore(strip, anchor.nextSibling);
        } else {
          var top = host.querySelector('.pg-progress-top') || host.querySelector('#weeklyReviewCard');
          if (top && top.parentNode === host) top.parentNode.insertBefore(strip, top);
          else host.appendChild(strip);
        }
      }
    }
    var weekly = host.querySelector('#weeklyReviewCard');
    if (weekly) enhanceWeeklyCoverageCard(weekly);
  }

  /* ── Flat injected styles ──────────────────────────────────────────── */
  function buildCss() {
    return [
      /* Text alternatives */
      '.lb-alt{margin:10px 0 0;border:1px solid var(--line,#e2e2dd);border-radius:12px;background:var(--surface-2,#f6f6f3);color:var(--ink,#121212);font-family:var(--font-ui,sans-serif);box-shadow:none!important;}',
      '.lb-alt summary{cursor:pointer;padding:8px 11px;font-size:12px;font-weight:700;line-height:1.35;color:var(--ink,#121212);list-style-position:inside;}',
      '.lb-alt summary:focus-visible{outline:2px solid var(--focus,#2a67e8);outline-offset:-2px;}',
      '.lb-alt[open] summary{border-bottom:1px solid var(--line,#e2e2dd);}',
      '.lb-alt-list{margin:0;padding:8px 12px 10px 27px;display:flex;flex-direction:column;gap:3px;font-size:12px;line-height:1.5;color:var(--ink,#121212);}',
      '.lb-alt-list li{margin:0;overflow-wrap:anywhere;white-space:pre-wrap;}',
      '.zpr-diagram-alt{margin-top:10px;}',
      'html[data-theme="dark"] .lb-alt{background:#10131b;border-color:rgba(255,255,255,.12);color:#e8eef9;}',
      'html[data-theme="dark"] .lb-alt summary{color:#e8eef9;}',
      'html[data-theme="dark"] .lb-alt-list{color:#e8eef9;}',

      /* Shared flat controls */
      '.zpr-btn{display:inline-flex;align-items:center;justify-content:center;gap:5px;min-height:30px;padding:0 11px;border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;background:var(--surface,#fff);color:var(--ink,#121212);font:inherit;font-size:11.5px;font-weight:650;line-height:1.2;cursor:pointer;box-shadow:none!important;transition:none;}',
      '.zpr-btn:hover:not(:disabled){background:var(--blue-soft,#eaf4ff);border-color:var(--blue-line,#c7e0fd);}',
      '.zpr-btn:disabled{opacity:.55;cursor:default;}',
      '.zpr-btn.is-primary{background:var(--blue,#0a7cf0)!important;border-color:var(--blue,#0a7cf0)!important;color:#fff!important;}',
      '.zpr-btn.is-primary:hover:not(:disabled){background:var(--blue,#0a7cf0)!important;border-color:var(--blue,#0a7cf0)!important;}',
      '.zpr-btn.is-danger{border-color:#d9a49b;color:#8f3227;background:var(--surface,#fff);}',
      'html[data-theme="dark"] .zpr-btn.is-danger{border-color:#7d463f;color:#ffd4cc;}',
      '.zpr-btn:focus-visible,.zpr-chip:focus-visible,.zpr-input:focus-visible,.zpr-select:focus-visible{outline:2px solid var(--focus,#0a7cf0);outline-offset:2px;}',
      '.zpr-input,.zpr-select{width:100%;min-height:34px;border:1px solid var(--line-strong,#c9c9c3);border-radius:9px;background:var(--surface,#fff);color:var(--ink,#121212);font:inherit;font-size:12.5px;line-height:1.3;padding:6px 8px;box-shadow:none!important;}',
      '.zpr-select{width:auto;min-width:120px;max-width:100%;}',
      '.zpr-inline-status{font-size:11px;line-height:1.4;color:var(--muted,#797977);}',
      '.zpr-inline-status.is-error{color:#9b2c2c;}',
      'html[data-theme="dark"] .zpr-inline-status.is-error{color:#f0a79c;}',
      '.zpr-action-btn,.zpr-mem-action,.zpr-mem-remove{box-shadow:none!important;transition:none;}',

      /* Memory review */
      '.zpr-mem-badge{display:inline-block;margin-left:6px;padding:1px 6px;border:1px solid var(--line,#e2e2dd);border-radius:999px;background:var(--surface-2,#f6f6f3);color:var(--muted,#616a7a);font-size:10px;font-weight:650;line-height:1.5;vertical-align:middle;white-space:nowrap;box-shadow:none!important;}',
      '.zpr-mem-badge.is-paused{border-color:#b58a2e;background:#fff8ec;color:#6e4c12;}',
      'html[data-theme="dark"] .zpr-mem-badge.is-paused{background:#2a2116;border-color:#6b5327;color:#f0c98a;}',
      '.zpr-mem-edit{display:flex;flex-wrap:wrap;align-items:flex-end;gap:8px;margin:4px 0 10px;padding:10px 11px;border:1px solid var(--line,#e2e2dd);border-radius:12px;background:var(--surface-2,#f6f6f3);box-shadow:none!important;}',
      '.zpr-edit-field{display:flex;flex-direction:column;gap:4px;flex:1 1 180px;min-width:0;font-size:11px;font-weight:650;color:var(--muted,#797977);}',
      '.zpr-edit-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;}',
      '.zpr-mem-bulk-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;padding-top:11px;border-top:1px solid var(--line,#e2e2dd);}',
      '.zpr-undo-toast{position:fixed;left:50%;bottom:calc(22px + env(safe-area-inset-bottom,0px));transform:translateX(-50%);z-index:260;display:flex;align-items:center;gap:10px;max-width:calc(100vw - 24px);padding:9px 11px 9px 14px;border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;background:var(--surface,#fff);color:var(--ink,#121212);font-size:12px;line-height:1.35;box-shadow:none!important;}',
      '.zpr-undo-toast[hidden]{display:none!important;}',
      '.zpr-undo-toast-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}',
      '.zpr-undo-toast .zpr-btn{min-height:26px;padding:0 10px;background:var(--blue,#0a7cf0)!important;border-color:var(--blue,#0a7cf0)!important;color:#fff!important;}',

      /* Vocabulary */
      '.zpr-vocab-lang-field{grid-column:1/-1;display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:11.5px;font-weight:650;color:var(--muted,#797977);}',
      '.zpr-vocab-filters{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 10px;}',
      '.zpr-vocab-filters-label{font-size:11px;font-weight:700;color:var(--muted,#797977);margin-right:2px;}',
      '.zpr-chip{display:inline-flex;align-items:center;gap:4px;min-height:28px;padding:0 10px;border:1px solid var(--line,#e2e2dd);border-radius:999px;background:var(--surface,#fff);color:var(--ink,#121212);font:inherit;font-size:11px;font-weight:650;line-height:1.1;cursor:pointer;box-shadow:none!important;transition:none;white-space:nowrap;}',
      '.zpr-chip:hover{background:var(--blue-soft,#eaf4ff);border-color:var(--blue-line,#c7e0fd);}',
      '.zpr-chip[aria-pressed="true"]{background:var(--blue-soft,#eaf4ff);border-color:var(--blue,#0a7cf0);color:var(--ink,#121212);font-weight:750;}',
      '.zpr-vocab-filter-note{margin:0 0 8px;padding:8px 10px;border:1px solid var(--line,#e2e2dd);border-radius:10px;background:var(--surface-2,#f6f6f3);color:var(--muted,#797977);font-size:11.5px;line-height:1.45;}',
      '.zpr-vocab-filter-note[hidden]{display:none!important;}',

      /* Timezone locale row */
      '.zpr-tz-row{margin-top:12px;padding-top:11px;border-top:1px solid var(--line,#e2e2dd);display:flex;flex-direction:column;gap:5px;}',
      '.zpr-tz-head{display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap;}',
      '.zpr-tz-label{font-size:11.5px;font-weight:700;color:var(--ink,#121212);}',
      '.zpr-tz-status{font-size:10.5px;line-height:1.4;color:var(--muted,#797977);}',
      '.zpr-tz-value{font-size:12px;line-height:1.45;color:var(--ink,#121212);overflow-wrap:anywhere;}',
      '.zpr-tz-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}',
      '.zpr-tz-note{font-size:10.5px;line-height:1.4;color:var(--muted,#797977);}',

      /* Curriculum coverage */
      '.zpr-coverage-strip{background:var(--surface,#fff)!important;border:1px solid var(--line,#e2e2dd)!important;border-radius:22px!important;box-shadow:none!important;padding:16px 18px!important;margin:14px 0 0;}',
      '.zpr-cov-head{display:flex;align-items:baseline;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:10px;}',
      '.zpr-cov-title{margin:0;font-size:14.5px;font-weight:750;line-height:1.3;color:var(--ink,#121212);}',
      '.zpr-cov-sub{font-size:11px;line-height:1.4;color:var(--muted,#797977);}',
      '.zpr-cov-list{display:flex;flex-direction:column;gap:9px;}',
      '.zpr-cov-row{padding:10px 11px;border:1px solid var(--line,#e2e2dd);border-radius:12px;background:var(--surface-2,#f6f6f3);box-shadow:none!important;}',
      '.zpr-cov-top{display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:12.5px;line-height:1.4;color:var(--ink,#121212);}',
      '.zpr-cov-top b{font-weight:750;}',
      '.zpr-cov-meta{font-size:11px;font-weight:600;line-height:1.4;color:var(--muted,#797977);}',
      '.zpr-cov-meter{height:8px;margin:7px 0 6px;border:1px solid var(--line,#e2e2dd);border-radius:999px;background:var(--soft,#f0f0ed);overflow:hidden;}',
      '.zpr-cov-fill{display:block;height:100%;border-radius:999px;background:var(--blue,#0a7cf0);}',
      '.zpr-cov-detail{font-size:11.5px;line-height:1.5;color:var(--muted,#797977);overflow-wrap:anywhere;}',
      '.zpr-coverage-weekly{margin:10px 0 12px;padding:10px 11px;border:1px solid var(--line,#e2e2dd);border-radius:12px;background:var(--surface-2,#f6f6f3);box-shadow:none!important;}',
      '.zpr-coverage-weekly .zpr-cov-head{margin-bottom:8px;}',
      '.zpr-coverage-weekly .zpr-cov-list{gap:8px;}',
      '.zpr-coverage-weekly .zpr-cov-row{padding:8px 9px;background:var(--surface,#fff);}',
      '@media(max-width:640px){.zpr-coverage-strip{padding:13px 13px!important;}.zpr-cov-top{align-items:flex-start;}.zpr-mem-bulk-row .zpr-btn{width:100%;}}'
    ].join('\n');
  }

  function ensureStyle() {
    try {
      if (document.getElementById(STYLE_ID)) return;
      var style = document.createElement('style');
      style.id = STYLE_ID;
      style.textContent = buildCss();
      (document.head || document.documentElement).appendChild(style);
    } catch (e) {}
  }

  /* ── Discovery and observers ───────────────────────────────────────── */
  function enhanceAll() {
    try { enhanceStudySurfaces(byId('thread') || document); } catch (e) {}
    try { enhanceStudySurfaces(byId('workspacePages') || document); } catch (e) {}
    try { enhanceProfileMemories(); } catch (e) {}
    try { enhanceVocabularyPage(); } catch (e) {}
    try { enhanceSettingsTimezone(); } catch (e) {}
    try { enhanceProgressCoverage(); } catch (e) {}
  }
  function scheduleEnhance() {
    if (pendingFlush) return;
    pendingFlush = setTimeout(function () {
      pendingFlush = 0;
      enhanceAll();
    }, 0);
  }
  function initObservers() {
    try {
      if (typeof MutationObserver === 'undefined') return;
      var targets = [byId('thread'), byId('workspacePages')];
      var any = false;
      targets.forEach(function (target) {
        if (!target) return;
        any = true;
        try {
          var mo = new MutationObserver(function (mutations) {
            for (var i = 0; i < mutations.length; i++) {
              var targetEl = mutations[i].target;
              if (targetEl && targetEl.nodeType === 1 && targetEl.closest) {
                if (targetEl.closest('.work-stream,.work-trace,.zpr-undo-toast,.lb-alt,.zpr-vocab-filters')) continue;
              }
              scheduleEnhance();
              return;
            }
          });
          mo.observe(target, { childList: true, subtree: true });
          observers.push(mo);
        } catch (e) {}
      });
      if (!any && document.body) {
        var bodyObserver = new MutationObserver(function () { scheduleEnhance(); });
        bodyObserver.observe(document.body, { childList: true, subtree: true });
        observers.push(bodyObserver);
      }
    } catch (e) {}
  }

  function wrapAfter(name, after) {
    try {
      var orig = window[name];
      if (typeof orig !== 'function' || orig.__zprWrapped) return;
      var wrapped = function () {
        var res = orig.apply(this, arguments);
        try { after(res, arguments); } catch (e) {}
        return res;
      };
      wrapped.__zprWrapped = true;
      window[name] = wrapped;
    } catch (e) {}
  }

  function installWrappers() {
    wrapAfter('buildStudyBlocks', function (res, args) {
      if (res) enhanceStudyBlocksElement(res, args && args[0]);
    });
    wrapAfter('renderProfilePage', function () { enhanceProfileMemories(); });
    wrapAfter('renderSettingsPage', function () { enhanceSettingsTimezone(); });
    wrapAfter('renderSettingsLanguageCard', function (res) {
      if (res && res.nodeType === 1) ensureTimezoneRow(res);
    });
    wrapAfter('renderVocabularyPage', function () { enhanceVocabularyPage(); });
    wrapAfter('renderVocabularyPageList', function () { applyVocabLanguageFilter(); });
    wrapAfter('renderProgressPage', function () { enhanceProgressCoverage(); });
    wrapAfter('applyProfileSnapshot', function () {
      try { updateVocabDefaultLanguage(); } catch (e) {}
      try { updateTimezoneRow(); } catch (e) {}
    });
    try {
      var origWeekly = window.renderWeeklyReviewCard;
      if (typeof origWeekly === 'function' && !origWeekly.__zprWeeklyWrapped) {
        var weeklyWrap = function () {
          var card = origWeekly.apply(this, arguments);
          try {
            if (card && card.nodeType === 1) enhanceWeeklyCoverageCard(card);
            else enhanceProgressCoverage();
          } catch (e) {}
          return card;
        };
        weeklyWrap.__zprWeeklyWrapped = true;
        weeklyWrap.__zprWrapped = true;
        window.renderWeeklyReviewCard = weeklyWrap;
      }
    } catch (e) {}
    try {
      if (typeof window.saveVocabPageEntry === 'function' && !window.saveVocabPageEntry.__zprWrapped) {
        var vocabSave = function () { saveVocabWithLanguage(); };
        vocabSave.__zprWrapped = true;
        window.saveVocabPageEntry = vocabSave;
      }
    } catch (e) {}
  }

  function init() {
    ensureStyle();
    initTimezoneCapture();
    installWrappers();
    enhanceAll();
    initObservers();
  }

  window.ZivoPersonalization = {
    __zprInstalled: true,
    storage: { timezoneKey: TZ_KEY },
    blockTextAlternative: blockTextAlternative,
    enhanceStudySurfaces: enhanceStudySurfaces,
    practiceDueWords: practiceDueVocab,
    refreshTimezone: refreshTimezoneFromBrowser,
    state: function () {
      return {
        editId: memUi.editingId,
        langFilter: vocabUi.langFilter,
        vocabSelected: vocabUi.selectedLang,
        timezone: tzState.captured ? tzState.captured.timezone : '',
        locale: tzState.captured ? tzState.captured.locale : '',
        coverageStatus: coverageState.status
      };
    }
  };

  if (document.readyState === 'loading') {
    try { document.addEventListener('DOMContentLoaded', init, { once: true }); } catch (e) {}
  } else {
    init();
  }
})();
