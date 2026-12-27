/* Zivo code verification v2 UI: verdict-first check card, fix stage,
   language chooser and live card loop controls. Additive module; v1 cards
   stay rendered by lbBuildCodeReview. ASCII only. */
(function () {
  'use strict';
  if (window.ZivoVerify && window.ZivoVerify.__installed) return;

  var ZL = window.ZivoLearning || null;
  var VERIFY_INTENT_RE = /\b(check|verify|review|fix|repair)\b[\s\S]{0,40}\b(code|snippet|function|query|program|bug)\b|\b(code|snippet)\s+(check|review|fix|to\s+fix)\b|\bfix\s+(the|this)\s+code\b|\bcheck\s+the\s+ai\b|\b(is\s+this|is\s+it)\s+(code\s+)?(right|correct|wrong|buggy)\b|\b(practice|exercise|another|next|new)\b[\s\S]{0,40}\b(code|snippet|function|query|program)\b/i;
  var PRACTICE_RE = /\b(practice|exercise|quiz|another|next|new|harder|easier|surprise|give\s+me|show\s+me|generate|create|make|example)\b/i;
  var LANG_HINT_RE = /\b(python3?|py|javascript|js|node|typescript|ts|java|kotlin|c\+\+|cpp|csharp|c#|c|go|golang|rust|ruby|php|swift|dart|scala|elixir|erlang|racket|bash|shell|mysql|postgresql|postgres|mssql|oracle|pandas|sql|sqlite)\b/i;
  var PASTED_CODE_RE = /```[\s\S]*?```|(?:^|\n)(?:[ \t]{2,}|\t)(?:def|class|function|const|let|var|public|private|static|int|void|return|if|for|while|SELECT|INSERT|UPDATE|DELETE|#include|using|package|func)\b/;
  function hasPastedCode(text) {
    var s = String(text || '');
    if (!s) return false;
    if (/```[\s\S]*?```/.test(s)) return true;
    if (PASTED_CODE_RE.test(s)) return true;
    var lines = s.split(/\n/).map(function (l) { return l.trim(); }).filter(Boolean);
    if (lines.length < 2) return false;
    var signals = lines.filter(function (l) { return /[{};=<>]|->|:=|\breturn\b|\bdef\b|\bclass\b|\bfunction\b/.test(l); }).length;
    return signals >= Math.max(2, Math.floor(lines.length / 2));
  }
  function textNamesLanguage(text) {
    return LANG_HINT_RE.test(String(text || ''));
  }
  var LEVELS = ['intro', 'core', 'stretch'];
  var LEVEL_LABELS = { intro: 'Starter', core: 'Standard', stretch: 'Challenge' };
  var VERIFY = { __installed: true };
  var langCache = [];
  var langLoading = null;
  var SENSE_TOTAL = 4;
  var senseAwaiting = false;
  function senseKey() {
    var d = new Date();
    return 'zivo-code-sense-' + d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate();
  }
  function senseGet() {
    try {
      var raw = window.sessionStorage.getItem(senseKey());
      var s = raw ? JSON.parse(raw) : null;
      return (s && typeof s === 'object') ? s : null;
    } catch (e) { return null; }
  }
  function senseSave(s) {
    try { window.sessionStorage.setItem(senseKey(), JSON.stringify(s)); } catch (e) {}
  }
  function senseClear() {
    try { window.sessionStorage.removeItem(senseKey()); } catch (e) {}
  }
  function sensePrompt(step, lang) {
    var l = lang || 'Python';
    if (step === 0) return 'Code Sense 1 of 4: Give me a sound ' + l + ' practice code check.';
    if (step === 1) return 'Code Sense 2 of 4: Give me a buggy ' + l + ' practice code check.';
    if (step === 2) return 'Code Sense 3 of 4: Give me a ' + l + ' practice code fix.';
    return 'Code Sense 4 of 4: Give me a twin ' + l + ' practice code check.';
  }
  function clearSenseButtons() {
    var bs = document.querySelectorAll('.cr2-sense-next');
    for (var i = 0; i < bs.length; i++) {
      try { if (bs[i].parentNode) bs[i].parentNode.removeChild(bs[i]); } catch (e) {}
    }
  }
  function codeSenseLaunch(lang) {
    var l = lang === 'mix' ? 'Python' : (lang || 'Python');
    clearSenseButtons();
    senseSave({ step: 0, lang: l });
    senseAwaiting = true;
    ask(sensePrompt(0, l));
  }
  function codeSenseStart() {
    var prefs = currentPrefs();
    var code = prefs && prefs.code && typeof prefs.code === 'object' ? prefs.code : {};
    if (!code.lang || code.lang === 'mix') {
      openChooser({ sense: true, level: code.level || 'core' });
      return;
    }
    codeSenseLaunch(code.lang);
  }
  function codeSenseNext() {
    var s = senseGet();
    if (!s) { toast('Start Code Sense from the Tools menu.'); return; }
    var step = Math.max(0, Number(s.step) || 0) + 1;
    clearSenseButtons();
    if (step >= SENSE_TOTAL) {
      senseClear();
      toast('Code Sense complete. Nice work.');
      return;
    }
    s.step = step;
    senseSave(s);
    senseAwaiting = true;
    ask(sensePrompt(step, s.lang));
  }

  function absorbLanguages(list) {
    if (!Array.isArray(list)) return langCache.slice();
    var out = langCache.slice();
    list.forEach(function (x) {
      var s = typeof x === 'string' ? x.trim() : '';
      if (s && out.indexOf(s) < 0) out.push(s);
    });
    if (out.length) langCache = out;
    return langCache.slice();
  }
  function loadLanguages() {
    if (langCache.length) return Promise.resolve(langCache.slice());
    if (langLoading) return langLoading;
    langLoading = fetch('/api/learning/code_languages', { credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) { if (d && d.ok && Array.isArray(d.languages)) absorbLanguages(d.languages); return langCache.slice(); })
      .catch(function () { return langCache.slice(); })
      .then(function (list) { langLoading = null; return list; });
    return langLoading;
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function button(label, cls, onClick, attrs) {
    var b = el('button', cls || 'zl-btn', label);
    b.type = 'button';
    if (attrs) Object.keys(attrs).forEach(function (k) { if (attrs[k] !== undefined && attrs[k] !== null) b.setAttribute(k, String(attrs[k])); });
    if (typeof onClick === 'function') b.addEventListener('click', onClick);
    return b;
  }
  function toast(msg) {
    try { if (ZL && ZL.toast) { ZL.toast(msg); return; } } catch (e) {}
    try { if (typeof window.toast === 'function') { window.toast(msg); return; } } catch (e) {}
  }
  function api(action, payload) {
    if (ZL && ZL.api) return ZL.api(action, payload);
    var p = Object.assign({ action: action }, payload || {});
    return fetch('/api/learning/action', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(p) }).then(function (r) { return r.json().catch(function () { return {}; }); });
  }
  function currentSid() {
    try { if (ZL && ZL.sid) return ZL.sid(); } catch (e) {}
    try { if (typeof sessionId === 'string') return sessionId; } catch (e) {}
    return '';
  }
  function currentPrefs() {
    try { if (ZL && ZL.prefs && typeof ZL.prefs === 'object') return ZL.prefs; } catch (e) {}
    return {};
  }
  function ask(text) {
    var s = String(text || '').trim();
    if (!s) return;
    try { if (ZL && ZL.ask) { ZL.ask(s); return; } } catch (e) {}
    try { if (typeof window.askFollowUp === 'function') { window.askFollowUp(s); return; } } catch (e) {}
    try {
      var inp = document.getElementById('input');
      if (inp) { inp.value = s; inp.dispatchEvent(new Event('input', { bubbles: true })); if (typeof window.submitFromInput === 'function') window.submitFromInput(); }
    } catch (e) {}
  }
  function words(text) {
    var m = String(text || '').toLowerCase().match(/[a-z0-9]+/g);
    return m ? m.filter(function (w) { return w.length > 1 && ['the', 'and', 'for', 'with', 'that', 'this', 'its', 'is', 'it', 'to', 'of', 'in', 'on', 'a', 'an', 'or', 'as', 'be', 'by'].indexOf(w) < 0; }) : [];
  }
  function lineIndent(text) {
    var m = /^(\s*)/.exec(String(text || ''));
    return m ? m[1].length : 0;
  }
  function linesLabel(nums) {
    var arr = Array.from(nums).sort(function (a, b) { return a - b; });
    if (!arr.length) return '';
    if (arr.length === 1) return 'line ' + arr[0];
    return 'lines ' + arr.slice(0, -1).join(', ') + ' and ' + arr[arr.length - 1];
  }
  function highlight(codeEl, line, lang) {
    try {
      if (typeof window.crHighlightLine === 'function') {
        codeEl.appendChild(window.crHighlightLine(line, lang));
        return;
      }
    } catch (e) {}
    codeEl.textContent = String(line == null ? '' : line);
  }
  function mergeSolution(block, solution) {
    if (!solution || typeof solution !== 'object') return block;
    ['explanation', 'key_points', 'fix', 'fix_points', 'fix_hints', 'checks', 'accepted_fixes', 'verdict', 'line', 'line_end', 'bug_family'].forEach(function (k) {
      if (solution[k] !== undefined && solution[k] !== null) block[k] = solution[k];
    });
    if (Array.isArray(solution.fix_options)) block.fix_options = solution.fix_options;
    return block;
  }
  function normalizeBlock(raw) {
    var b = Object.assign({}, raw || {});
    b.task = b.task === 'fix' ? 'fix' : 'check';
    b.language = b.language || 'Python';
    b.lines = String(b.code || '').replace(/\r\n?/g, '\n').split('\n');
    while (b.lines.length && !b.lines[0].trim()) b.lines.shift();
    while (b.lines.length && !b.lines[b.lines.length - 1].trim()) b.lines.pop();
    b.code = b.lines.join('\n');
    b.fix_options = (Array.isArray(b.fix_options) ? b.fix_options : []).map(function (o, i) {
      return { id: String(o && o.id || String.fromCharCode(65 + i)).slice(0, 1), line: Number(o && o.line) || 1, replacement: String(o && o.replacement || ''), say: String(o && o.say || '') };
    });
    b.key_points = Array.isArray(b.key_points) ? b.key_points.map(String) : [];
    b.fix_points = Array.isArray(b.fix_points) ? b.fix_points.map(String) : [];
    b.fix_hints = Array.isArray(b.fix_hints) ? b.fix_hints.map(String) : [];
    b.trace_cases = (Array.isArray(b.trace_cases) ? b.trace_cases : []).map(function (tc) {
      var steps = (tc && Array.isArray(tc.steps) ? tc.steps : []).map(function (st) {
        return {
          line: Math.max(1, Number(st && st.line) || 1),
          note: String(st && st.note || '').slice(0, 160),
          vars: (Array.isArray(st && st.vars) ? st.vars : []).map(function (v) {
            return { name: String(v && v.name || '').slice(0, 24), value: String(v && v.value || '').slice(0, 40) };
          }).filter(function (v) { return !!v.name; })
        };
      });
      return { input: String(tc && tc.input || '').slice(0, 80), steps: steps };
    }).filter(function (tc) { return tc.steps.length; });
    b.fix_feedback = '';
    return b;
  }
  function normalizeState(raw, block) {
    var r = (raw && typeof raw === 'object') ? raw : {};
    var status = ['solved', 'wrong', 'revealed'].indexOf(r.status) >= 0 ? r.status : '';
    var stage = ['judge', 'fix', 'done'].indexOf(r.stage) >= 0 ? r.stage : '';
    if (!stage) stage = status === 'solved' ? (block.task === 'fix' && !r.fix_ok ? 'fix' : 'done') : (status === 'revealed' ? 'done' : 'judge');
    var marked = [];
    (Array.isArray(r.marked) ? r.marked : []).forEach(function (v) {
      var n = Number(v);
      if (Number.isInteger(n) && n >= 1 && n <= block.lines.length && marked.indexOf(n) < 0) marked.push(n);
    });
    marked.sort(function (a, b) { return a - b; });
    return {
      v: 2, task: r.task || block.task || 'check', stage: stage,
      language: r.language || block.language || '',
      source: r.source || (block.check_meta && block.check_meta.source) || 'curated',
      verdict_choice: ['buggy', 'sound'].indexOf(r.verdict_choice) >= 0 ? r.verdict_choice : '',
      verdict_ok: typeof r.verdict_ok === 'boolean' ? r.verdict_ok : null,
      marked: marked,
      explanation: typeof r.explanation === 'string' ? r.explanation.slice(0, 600) : '',
      explain_score: Math.max(0, Math.min(100, Number(r.explain_score) || 0)),
      explain_pass: !!r.explain_pass,
      status: status,
      reason: typeof r.reason === 'string' ? r.reason : '',
      attempts: Math.max(0, Math.floor(Number(r.attempts) || 0)),
      confidence: ['sure', 'mostly', 'guess'].indexOf(r.confidence) >= 0 ? r.confidence : '',
      fix_mode: typeof r.fix_mode === 'string' ? r.fix_mode : '',
      fix_choice: typeof r.fix_choice === 'string' ? r.fix_choice : '',
      fix_input: typeof r.fix_input === 'string' ? r.fix_input.slice(0, 1200) : '',
      fix_pass: typeof r.fix_pass === 'boolean' ? r.fix_pass : null,
      fix_reason: typeof r.fix_reason === 'string' ? r.fix_reason : '',
      fix_score: Math.max(0, Math.min(100, Number(r.fix_score) || 0)),
      fix_ok: !!r.fix_ok,
      fix_attempts: Math.max(0, Math.floor(Number(r.fix_attempts) || 0)),
      fix_why_ok: !!r.fix_why_ok,
      fix_why_score: Math.max(0, Math.min(100, Number(r.fix_why_score) || Number(r.fix_why_score) || 0)),
      fix_hint_rung: Math.max(0, Math.min(3, Number(r.fix_hint_rung) || 0)),
      fix_conf: ['sure', 'mostly', 'guess'].indexOf(r.fix_conf) >= 0 ? r.fix_conf : '',
      fix_seen: !!r.fix_seen,
      alt_ok: !!r.alt_ok,
      hinted: !!r.hinted,
      reported: !!r.reported,
      report_kind: typeof r.report_kind === 'string' ? r.report_kind : '',
      stage_reason: typeof r.stage_reason === 'string' ? r.stage_reason : '',
    };
  }
  function isLocked(st) {
    return st.stage === 'done' && (st.status === 'solved' || st.status === 'revealed');
  }
  function expectedLineSet(block) {
    var out = [];
    if (block.verdict === 'buggy') {
      var s = Number(block.line) || 0, e = Number(block.line_end) || s;
      for (var n = s; n <= e; n++) if (n >= 1 && n <= block.lines.length) out.push(n);
    }
    return out;
  }
  function resultCopy(block, st) {
    if (!st.status) return null;
    if (st.task === 'fix' && st.fix_seen && st.stage === 'done') {
      return { cls: 'is-revealed', title: 'Fix revealed.', text: 'Compare one reference fix with what you would change.' };
    }
    if (st.status === 'revealed') {
      return { cls: 'is-revealed', title: 'Answer revealed.', text: 'Compare the reason with what you noticed.' };
    }
    if (st.status === 'solved') {
      if (st.stage === 'fix') {
        return { cls: 'is-good', title: 'Right call - now fix it.', text: (block.fix_options && block.fix_options.length) ? 'Pick the smallest repair, then check it.' : 'Correct the buggy line, then check your fix.' };
      }
      if (st.stage === 'done' && st.fix_ok) {
        return { cls: 'is-good', title: 'Fix accepted.', text: st.fix_why_ok ? 'Your reason also explains why it works.' : 'Compare your fix with the reference below.' };
      }
      if (block.verdict === 'sound' || st.verdict_choice === 'sound') {
        return { cls: 'is-good', title: 'Correct - the code is sound.', text: st.attempts > 1 ? 'Found on try ' + st.attempts + '.' : 'Nice read. Compare your reason with the full one below.' };
      }
      var where = block.line ? (block.line === (block.line_end || block.line) ? 'line ' + block.line : 'lines ' + block.line + '-' + (block.line_end || block.line)) : 'the buggy line';
      return { cls: 'is-good', title: 'Bug found on ' + where + '.', text: st.attempts > 1 ? 'Found on try ' + st.attempts + '.' : 'Nice read. Compare your reason with the full one below.' };
    }
    if (st.reason === 'wrong_verdict') {
      var soundNow = block.verdict === 'sound';
      return { cls: '', title: 'Wrong call.', text: soundNow ? 'This code is sound. Look for the invariant that holds.' : 'This code actually has a bug. Check which line breaks the contract.' };
    }
    if (st.reason === 'false_alarm') {
      return { cls: '', title: 'False alarm.', text: 'This code is sound, so no line is a bug. Clear the mark and explain why it holds.' };
    }
    if (st.reason === 'missing_reason') {
      if (block.verdict === 'sound') {
        return { cls: '', title: 'Right call - now explain why it holds.', text: 'Name the invariant or key case that keeps the code sound.' };
      }
      return { cls: '', title: 'Right call - now explain why.', text: 'Name the failing input, the wrong behavior and why it happens.' };
    }
    if (st.reason === 'missing') return { cls: '', title: 'Almost there.', text: 'Part of the bug is marked, but another root-cause line is missing.' };
    if (st.reason === 'extra') return { cls: '', title: 'Too many lines.', text: 'Keep only the line or range that is the root cause, then check again.' };
    if (st.reason === 'partial') return { cls: '', title: 'Partly right.', text: 'One marked line is part of the bug, but the selection also includes a line that is not the cause.' };
    return { cls: '', title: 'Not quite.', text: 'Those lines are not the root cause. Trace the values and try another line.' };
  }
  function fixCopy(block, st, feedback) {
    if (st.fix_seen) return { cls: 'is-revealed', title: 'Fix revealed.', text: 'Compare the reference fix with the change you would make.' };
    if (st.fix_ok) {
      return { cls: 'is-good', title: 'Fix accepted.', text: st.fix_why_ok ? 'Your reason also explains why it works.' : 'Compare your fix with the reference below.' };
    }
    if (st.fix_reason) {
      var msg = feedback || (st.fix_reason === 'wrong_fix' ? 'That repair does not meet the contract. Try another.' : st.fix_reason === 'unmatched' ? 'Not matched to a known fix. Compare with the reference or send it for review.' : st.fix_reason === 'partial' ? 'Close, but this repair is not one of the accepted minimal fixes.' : st.fix_reason === 'missing' ? 'Say the fix so it names what changes and why it works.' : 'Try a different repair.');
      return { cls: '', title: st.fix_reason === 'unmatched' ? 'Not matched yet.' : 'Not quite.', text: msg };
    }
    return null;
  }

  function buildCard(rawBlock, opts) {
    opts = opts || {};
    var block = normalizeBlock(rawBlock);
    var state = normalizeState(opts.savedState, block);
    var card = el('div', 'lb-card lb-codereview-card cr-card cr2-card');
    var sessionId = opts.sessionId || currentSid();
    var messageId = (opts.messageId !== undefined && opts.messageId !== null) ? opts.messageId : null;
    var blockIndex = (opts.blockIndex !== undefined && opts.blockIndex !== null) ? Number(opts.blockIndex) : 0;
    var hintUsed = state.hinted;
    var dirty = false;
    var busy = false;
    var lastFeedback = '';
    var judgeFeedback = null;
    var lastWitness = null;
    var showWitness = false;
    var focusIdx = 0;
    var activeMode = state.fix_mode === 'edit' || state.fix_mode === 'say' ? state.fix_mode : ((block.fix_options && block.fix_options.length) ? 'choice' : 'edit');
    var selectedFix = state.fix_choice || '';
    var fixEditValue = state.fix_mode === 'edit' ? state.fix_input : '';
    var fixSayValue = state.fix_mode === 'say' ? state.fix_input : '';
    var fixWhyValue = '';
    var fixHintRung = state.fix_hint_rung || 0;
    var choice = state.verdict_choice || '';
    var confidence = state.confidence || '';
    var markedSet = new Set(state.marked || []);
    var explanationValue = state.explanation || '';
    var anchor = null;
    var showHint = false;
    var showTrace = false;
    var traceCaseIdx = 0;
    var traceStepIdx = 0;
    var showFixHint = false;
    var showLanguageSwitch = false;
    var stopped = false;

    // Header
    var langBadge = el('span', 'cr-lang', block.language === 'SQL' ? 'SQL' : block.language);
    var kickerLabel = block.task === 'fix' ? 'Fix the code' : 'Code check';
    if (typeof window.lbHead === 'function') {
      card.appendChild(window.lbHead(kickerLabel, block.title || (block.task === 'fix' ? 'Check, then fix' : 'Right or Wrong?'), langBadge));
    } else {
      var head = el('div', 'lb-head');
      head.appendChild(el('span', 'lb-kicker', kickerLabel));
      if (block.title) head.appendChild(el('span', 'lb-title', block.title));
      head.appendChild(langBadge);
      card.appendChild(head);
    }
    var provText = '';
    if (state.source === 'pasted') provText = 'Your pasted snippet - reviewed against its contract';
    else if (state.source === 'generated') provText = 'Live generated for this check';
    else if (state.source === 'fallback') provText = 'Live generation was busy - from the vetted set';
    else if (state.source === 'curated') provText = 'From the vetted set';
    if (provText) card.appendChild(el('p', 'cr2-provenance', provText));
    var promptEl = el('p', 'cr-prompt', block.prompt);
    card.appendChild(promptEl);

    // Code panel
    var panel = el('div', 'cr-code-panel');
    var panelTools = el('div', 'cr-code-tools');
    var copyCodeBtn = button('Copy code', 'cr2-mini-btn', function () {
      var txt = String(block.code || '');
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(txt);
        else { var taCopy = el('textarea', 'zl-sr'); taCopy.value = txt; document.body.appendChild(taCopy); taCopy.select(); document.execCommand('copy'); taCopy.remove(); }
        toast('Code copied');
      } catch (e) {}
    }, { 'aria-label': 'Copy code snippet' });
    var wrapCodeBtn = button('Wrap lines', 'cr2-mini-btn', function () {
      panel.classList.toggle('is-wrap');
      var on = panel.classList.contains('is-wrap');
      wrapCodeBtn.textContent = on ? 'No wrap' : 'Wrap lines';
      wrapCodeBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    }, { 'aria-pressed': 'false', 'aria-label': 'Toggle code line wrapping' });
    panelTools.append(copyCodeBtn, wrapCodeBtn);
    panel.appendChild(panelTools);
    var scroller = el('div', 'cr-code-scroll');
    scroller.tabIndex = 0;
    scroller.setAttribute('role', 'group');
    scroller.setAttribute('aria-label', 'Scrollable code snippet');
    var linesEl = el('div', 'cr-lines');
    var lineBtns = [];
    block.lines.forEach(function (ln, i) {
      var n = i + 1;
      var b = button('', 'cr-line', null, { 'data-line': String(n), 'aria-pressed': 'false' });
      b.type = 'button';
      b.tabIndex = i === 0 ? 0 : -1;
      var no = el('span', 'cr-line-no', String(n));
      no.setAttribute('aria-hidden', 'true');
      var cell = el('span', 'cr-code-cell');
      var code = el('code', 'cr-code');
      highlight(code, ln, block.language);
      cell.appendChild(code);
      var flag = el('span', 'cr-line-flag');
      flag.setAttribute('aria-hidden', 'true');
      flag.innerHTML = '<span class="cr2-mark-glyph">!</span>';
      b.append(no, cell, flag);
      b.addEventListener('click', function () {
        if (!judgeActive() || choice !== 'buggy' || busy) return;
        focusIdx = i;
        toggleLine(n);
      });
      b.addEventListener('focus', function () { focusIdx = i; });
      b.addEventListener('keydown', function (ev) {
        if (['ArrowDown', 'ArrowUp', 'Home', 'End'].indexOf(ev.key) < 0 && !(ev.shiftKey && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp'))) return;
        ev.preventDefault();
        var idx = n - 1;
        if (ev.key === 'ArrowDown') idx = Math.min(block.lines.length - 1, idx + 1);
        else if (ev.key === 'ArrowUp') idx = Math.max(0, idx - 1);
        else if (ev.key === 'Home') idx = 0;
        else if (ev.key === 'End') idx = block.lines.length - 1;
        if (ev.shiftKey && (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') && judgeActive() && choice === 'buggy' && !busy) {
          if (anchor === null) anchor = n;
          markRange(anchor, idx + 1);
          if (lineBtns[idx]) lineBtns[idx].focus();
          return;
        }
        if (lineBtns[idx]) lineBtns[idx].focus();
        anchor = null;
      });
      lineBtns.push(b);
      linesEl.appendChild(b);
    });
    scroller.appendChild(linesEl);
    panel.appendChild(scroller);
    card.appendChild(panel);

    // Mark status row
    var markRow = el('div', 'cr-mark-row');
    var markStatus = el('p', 'cr-mark-status');
    markStatus.setAttribute('aria-live', 'polite');
    var clearBtn = button('Clear mark', 'cr-clear', function () {
      if (!judgeActive() || busy) return;
      markedSet = new Set();
      anchor = null;
      if (state.status === 'wrong') dirty = true;
      paint();
      try { if (lineBtns[0]) lineBtns[0].focus(); } catch (e) {}
    });
    markRow.append(markStatus, clearBtn);
    card.appendChild(markRow);

    // Verdict row
    var verdictRow = el('div', 'cr2-verdict-row');
    verdictRow.setAttribute('role', 'group');
    verdictRow.setAttribute('aria-label', 'Is this code right or wrong?');
    var vRight = button('Looks right', 'cr2-verdict', function () { setChoice('sound'); }, { 'aria-pressed': 'false' });
    var vBug = button('Has a bug', 'cr2-verdict', function () { setChoice('buggy'); }, { 'aria-pressed': 'false' });
    var vNot = button('Not sure', 'cr2-not-sure', function () {
      if (!judgeActive() || busy) return;
      choice = 'unsure';
      dirty = true;
      paint();
    });
    verdictRow.append(vRight, vBug, vNot);
    card.appendChild(verdictRow);

    // Confidence row
    var confRow = el('div', 'cr2-conf-row');
    var confLabel = el('span', 'cr2-mini-label', 'Confidence (optional)');
    confRow.appendChild(confLabel);
    var confBtns = [];
    [['sure', 'Sure'], ['mostly', 'Mostly'], ['guess', 'Guessing']].forEach(function (pair) {
      var cb = button(pair[1], 'cr2-conf-chip', function () {
        if (!judgeActive() || busy) return;
        confidence = confidence === pair[0] ? '' : pair[0];
        dirty = state.status === 'wrong';
        paint();
      }, { 'aria-pressed': 'false' });
      confBtns.push({ key: pair[0], el: cb });
      confRow.appendChild(cb);
    });
    card.appendChild(confRow);

    // Not sure panel
    var notSurePanel = el('div', 'cr2-notes cr2-notsure');
    notSurePanel.hidden = true;
    var notSureText = el('p', 'cr2-note-text', 'It is fine to be unsure. Ask for one hint, read a plain description of the code, or come back later.');
    var notSureRow = el('div', 'cr2-inline-btns');
    var notSureHintBtn = button('Give me a hint', 'cr2-mini-btn', function () {
      showHint = true;
      hintUsed = true;
      dirty = state.status === 'wrong';
      paint();
    });
    var notSureTraceBtn = button('Trace it', 'cr2-mini-btn', function () {
      showTrace = !showTrace;
      if (showTrace) {
        traceStepIdx = 0;
        hintUsed = true;
        if (state.status === 'wrong') dirty = true;
        if (!block.trace_cases || !block.trace_cases.length) {
          showTrace = false;
        }
      }
      paint();
    });
    var notSureParkBtn = button('Park it', 'cr2-mini-btn', function () {
      try { api('park_add', { question: 'Code check: ' + String(block.prompt || '').slice(0, 160), why: 'Deferred code check' }); } catch (e) {}
      toast('Parked for later');
    });
    var notSurePickBtn = button('Pick a verdict first', 'cr2-mini-btn', function () {
      choice = '';
      paint();
      try { vRight.focus(); } catch (e) {}
    });
    notSureRow.append(notSureHintBtn, notSureTraceBtn, notSureParkBtn, notSurePickBtn);
    notSurePanel.append(notSureText, notSureRow);
    card.appendChild(notSurePanel);

    // Trace It stepper (authored execution-free walkthrough)
    var tracePanel = el('div', 'cr2-trace');
    tracePanel.hidden = true;
    tracePanel.setAttribute('role', 'group');
    tracePanel.setAttribute('aria-label', 'Trace a sample input step by step');
    var traceCaseRow = el('div', 'cr2-trace-cases');
    var traceHead = el('div', 'cr2-trace-head');
    var traceStepLabel = el('span', 'cr2-mini-label cr2-trace-step');
    var traceInputLabel = el('span', 'cr2-trace-input');
    traceHead.append(traceStepLabel, traceInputLabel);
    var traceNote = el('p', 'cr2-trace-note');
    var traceVars = el('div', 'cr2-trace-vars');
    var traceActions = el('div', 'cr2-trace-actions');
    var tracePrevBtn = button('Back', 'cr2-mini-btn', function () {
      if (traceStepIdx > 0) traceStepIdx--;
      paintTrace();
    });
    var traceNextBtn = button('Next step', 'cr2-mini-btn is-primary', function () {
      var tc = block.trace_cases && block.trace_cases[traceCaseIdx];
      var max = tc && tc.steps ? tc.steps.length - 1 : 0;
      if (traceStepIdx < max) traceStepIdx++;
      else { showTrace = false; paint(); }
      paintTrace();
    });
    var traceCloseBtn = button('Close trace', 'cr2-link-btn', function () { showTrace = false; paint(); });
    traceActions.append(tracePrevBtn, traceNextBtn, traceCloseBtn);
    tracePanel.append(traceCaseRow, traceHead, traceNote, traceVars, traceActions);
    card.appendChild(tracePanel);

    function paintTrace() {
      var cases = block.trace_cases || [];
      traceCaseRow.hidden = cases.length < 2;
      if (cases.length < 2) traceCaseRow.textContent = '';
      else {
        traceCaseRow.textContent = '';
        cases.forEach(function (tc, idx) {
          traceCaseRow.appendChild(button('Input: ' + (tc.input || (idx + 1)), 'cr2-trace-case' + (idx === traceCaseIdx ? ' is-chosen' : ''), function () {
            traceCaseIdx = idx;
            traceStepIdx = 0;
            paintTrace();
          }, { 'aria-pressed': idx === traceCaseIdx ? 'true' : 'false' }));
        });
      }
      var activeCase = cases[traceCaseIdx] || null;
      tracePanel.hidden = !(showTrace && activeCase && !isLocked(state));
      if (!activeCase || tracePanel.hidden) {
        lineBtns.forEach(function (b) { b.classList.remove('is-trace-line'); });
        return;
      }
      var steps = activeCase.steps || [];
      traceStepIdx = Math.max(0, Math.min(traceStepIdx, Math.max(0, steps.length - 1)));
      var step = steps[traceStepIdx] || null;
      if (!step) return;
      traceStepLabel.textContent = 'Step ' + (traceStepIdx + 1) + ' of ' + steps.length + ' - line ' + step.line;
      traceInputLabel.textContent = 'Input ' + (activeCase.input || '');
      traceNote.textContent = step.note || '';
      traceNote.hidden = !step.note;
      traceVars.textContent = '';
      (step.vars || []).forEach(function (v) {
        var row = el('div', 'cr2-trace-var');
        row.append(el('span', 'cr2-trace-vname', v.name), el('span', 'cr2-trace-veq', '='), el('code', 'cr2-trace-vval', v.value || ''));
        traceVars.appendChild(row);
      });
      traceVars.hidden = !(step.vars && step.vars.length);
      tracePrevBtn.disabled = traceStepIdx === 0;
      traceNextBtn.textContent = traceStepIdx >= steps.length - 1 ? 'Finish trace' : 'Next step';
      lineBtns.forEach(function (b, i) {
        b.classList.toggle('is-trace-line', !!(showTrace && (i + 1) === step.line));
      });
    }

    // Reason input
    var reasonId = 'cr2-reason-' + (window.__cr2Seq = (window.__cr2Seq || 0) + 1);
    var reasonLabel = el('label', 'cr-label');
    reasonLabel.htmlFor = reasonId;
    var reasonWrap = el('div', 'cr2-reason-wrap');
    var ta = el('textarea', 'cr-explain');
    ta.id = reasonId;
    ta.rows = 2;
    ta.maxLength = 600;
    ta.placeholder = 'In your own words: why is this a bug, or why is the code sound?';
    ta.setAttribute('aria-label', 'Explain your verdict');
    ta.value = explanationValue;
    var micBtn = button('Speak', 'cr2-mic-btn', function () {
      if (!judgeActive() || busy) return;
      if (!(ZL && typeof ZL.recordSpeech === 'function')) { toast('Voice input is not available here. Type your reason.'); return; }
      toast('Listening...');
      ZL.recordSpeech({
        onFinal: function (text) {
          ta.value = String(text || '').trim();
          explanationValue = ta.value;
          dirty = state.status === 'wrong';
          syncReasonHeight();
          updateCheckEnabled();
          try { ta.focus(); } catch (e) {}
        },
        onDone: function (text) {
          if (text) { ta.value = String(text || '').trim(); explanationValue = ta.value; updateCheckEnabled(); }
        }
      });
    }, { 'aria-label': 'Speak your reason', title: 'Speak your reason (editable before check)' });
    micBtn.type = 'button';
    reasonWrap.append(ta, micBtn);
    card.appendChild(reasonLabel);
    card.appendChild(reasonWrap);
    var reasonChips = el('div', 'cr2-reason-chips');
    [['This fails because ', 'Failure'], ['It should instead ', 'Expected'], ['The edge case is ', 'Edge case'], ['It works because ', 'Why it holds']].forEach(function (pair) {
      reasonChips.appendChild(button(pair[1], 'cr2-reason-chip', function () {
        if (!judgeActive() || busy) return;
        var cur = String(ta.value || '');
        if (!cur.trim()) ta.value = pair[0];
        else if (cur.slice(-2) !== '  ') ta.value = cur.replace(/\s+$/, '') + ' ' + pair[0].replace(/^\s+/, '').toLowerCase();
        explanationValue = ta.value;
        if (state.status === 'wrong') dirty = true;
        syncReasonHeight();
        updateCheckEnabled();
        try { ta.focus(); } catch (e) {}
      }, { 'aria-label': 'Start reason with ' + pair[1] }));
    });
    reasonChips.hidden = !judgeActive();
    card.appendChild(reasonChips);

    function syncReasonHeight() {
      if (!ta || ta.disabled) return;
      ta.style.height = 'auto';
      ta.style.height = Math.max(68, Math.min(190, ta.scrollHeight || 68)) + 'px';
    }

    // Actions
    var actions = el('div', 'cr-actions');
    var checkBtn = button('Check my review', 'cr-check', function () { submitJudge(); });
    var revealBtn = button('Show answer', 'cr-reveal', function () { submitReveal(); });
    actions.append(checkBtn, revealBtn);
    card.appendChild(actions);
    var errorEl = el('p', 'cr2-error');
    errorEl.setAttribute('role', 'alert');
    errorEl.hidden = true;
    card.appendChild(errorEl);

    // Judge result
    var result = el('div', 'cr-result');
    result.hidden = true;
    result.setAttribute('role', 'status');
    result.setAttribute('aria-live', 'polite');
    result.tabIndex = -1;
    var verdictEl = el('strong', 'cr-verdict');
    var feedbackEl = el('p', 'cr-feedback-text');
    var resultDetail = el('p', 'cr-feedback-text cr2-feedback-detail');
    resultDetail.hidden = true;
    var resultHint = el('p', 'cr-hint');
    result.append(verdictEl, feedbackEl, resultDetail, resultHint);
    card.appendChild(result);
    var witnessWrap = el('div', 'cr2-witness');
    witnessWrap.hidden = true;
    var witnessBtn = button('Show one check input', 'cr2-mini-btn', function () {
      showWitness = !showWitness;
      paintWitness();
    });
    var witnessText = el('p', 'cr2-witness-text');
    witnessText.hidden = true;
    witnessWrap.append(witnessBtn, witnessText);
    card.appendChild(witnessWrap);

    // Solution
    var solution = el('div', 'cr-solution');
    solution.hidden = true;
    function solBlock(cls, labelText, tag) {
      var box = el('div', 'cr-sol-block ' + cls);
      var lab = el('div', 'cr-sol-label', labelText);
      var bodyEl = el(tag || 'p', cls === 'cr2-sol-fix' ? 'cr-fix-code' : 'cr-sol-text');
      if (cls === 'cr2-sol-fix') bodyEl.setAttribute('tabindex', '0');
      box.append(lab, bodyEl);
      return { box: box, body: bodyEl };
    }
    var solWhy = solBlock('cr2-sol-why', 'Why it breaks or holds');
    var solFeedback = el('p', 'cr2-sol-feedback');
    solFeedback.hidden = true;
    var solPoints = solBlock('cr2-sol-points', 'Key ideas');
    var solFix = solBlock('cr2-sol-fix', 'One fix', 'pre');
    var solFixPoints = solBlock('cr2-sol-fixpoints', 'Why the fix works');
    var solChecks = solBlock('cr2-sol-checks', 'Check it with');
    solution.append(solWhy.box, solFeedback, solPoints.box, solFix.box, solFixPoints.box, solChecks.box);
    card.appendChild(solution);

    // Fix stage
    var fixSection = el('div', 'cr2-fix-section');
    fixSection.hidden = true;
    var fixHeading = el('p', 'cr2-fix-heading', 'Now fix it - pick the smallest repair.');
    fixSection.appendChild(fixHeading);
    var fixOptionsList = el('div', 'cr2-fix-options');
    var fixOptionBtns = [];
    function rebuildFixOptions() {
      fixOptionsList.textContent = '';
      fixOptionBtns = [];
      (block.fix_options || []).forEach(function (opt) {
        var optBtn = button('', 'cr2-fix-option', function () {
          if (!fixStageActive() || busy) return;
          activeMode = 'choice';
          selectedFix = opt.id;
          if (state.fix_reason) dirtyFix = true;
          paint();
        }, { 'data-fix-id': opt.id, 'aria-pressed': 'false' });
        var headRow = el('div', 'cr2-fix-opt-head');
        var badge = el('span', 'cr2-fix-id', opt.id);
        var say = el('span', 'cr2-fix-say', opt.say || ('Option ' + opt.id));
        headRow.append(badge, say);
        optBtn.appendChild(headRow);
        var diff = el('div', 'cr2-diff');
        var oldLine = block.lines[Math.max(0, Math.min(block.lines.length - 1, opt.line - 1))] || '';
        var minus = el('div', 'cr2-diff-row is-del');
        minus.append(el('span', 'cr2-diff-sign', '-'), el('code', '', oldLine));
        var plus = el('div', 'cr2-diff-row is-add');
        plus.append(el('span', 'cr2-diff-sign', '+'), el('code', '', opt.replacement));
        diff.append(minus, plus);
        optBtn.appendChild(diff);
        fixOptionBtns.push({ opt: opt, el: optBtn });
        fixOptionsList.appendChild(optBtn);
      });
    }
    rebuildFixOptions();
    fixSection.appendChild(fixOptionsList);
    var fixAltRow = el('div', 'cr2-fix-alt-row');
    var editToggleBtn = button('Change one line', 'cr2-mini-btn', function () {
      if (!fixStageActive() || busy) return;
      var hasOpts = !!(block.fix_options && block.fix_options.length);
      activeMode = activeMode === 'edit' ? (hasOpts ? 'choice' : 'edit') : 'edit';
      paint();
      try { if (activeMode === 'edit' && fixEditInput) fixEditInput.focus(); } catch (e) {}
    }, { 'aria-pressed': 'false' });
    var sayToggleBtn = button('Say the fix', 'cr2-mini-btn', function () {
      if (!fixStageActive() || busy) return;
      var hasOpts = !!(block.fix_options && block.fix_options.length);
      activeMode = activeMode === 'say' ? (hasOpts ? 'choice' : 'edit') : 'say';
      paint();
      if (activeMode === 'say') speakFix();
    }, { 'aria-pressed': 'false' });
    var fixHintBtn = button('Hint', 'cr2-mini-btn', function () {
      if (!fixStageActive() || busy) return;
      if (block.fix_hints.length) {
        fixHintRung = Math.min(block.fix_hints.length, Math.max(fixHintRung + 1, 1));
        if (fixHintRung > (state.fix_hint_rung || 0)) hintUsed = true;
      }
      showFixHint = true;
      paint();
    });
    fixAltRow.append(editToggleBtn, sayToggleBtn, fixHintBtn);
    fixSection.appendChild(fixAltRow);
    var fixEditWrap = el('div', 'cr2-edit-wrap');
    fixEditWrap.hidden = true;
    var fixEditInput = el('input', 'cr2-line-input');
    fixEditInput.type = 'text';
    fixEditInput.maxLength = 240;
    fixEditInput.placeholder = 'Type the corrected line';
    fixEditInput.setAttribute('aria-label', 'Corrected line');
    fixEditInput.value = fixEditValue;
    fixEditInput.addEventListener('input', function () { fixEditValue = fixEditInput.value; if (state.fix_reason) dirtyFix = true; paint(); });
    fixEditInput.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); submitFix(); }
    });
    fixEditWrap.appendChild(fixEditInput);
    fixSection.appendChild(fixEditWrap);
    var fixSayWrap = el('div', 'cr2-edit-wrap');
    fixSayWrap.hidden = true;
    var fixSayInput = el('textarea', 'cr-explain cr2-say-input');
    fixSayInput.rows = 2;
    fixSayInput.maxLength = 1200;
    fixSayInput.placeholder = 'Say the fix in your own words (editable before check)';
    fixSayInput.setAttribute('aria-label', 'Say the fix');
    fixSayInput.value = fixSayValue;
    fixSayInput.addEventListener('input', function () { fixSayValue = fixSayInput.value; if (state.fix_reason) dirtyFix = true; paint(); });
    fixSayInput.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); submitFix(); }
    });
    fixSayWrap.appendChild(fixSayInput);
    fixSection.appendChild(fixSayWrap);
    var fixHintText = el('p', 'cr2-hint-text');
    fixHintText.hidden = true;
    fixSection.appendChild(fixHintText);
    var fixWhyWrap = el('div', 'cr2-why-wrap');
    var fixWhyInput = el('input', 'cr2-line-input');
    fixWhyInput.type = 'text';
    fixWhyInput.maxLength = 240;
    fixWhyInput.placeholder = 'Optional: one line on why this fix works';
    fixWhyInput.setAttribute('aria-label', 'Why this fix works');
    fixWhyWrap.appendChild(fixWhyInput);
    fixSection.appendChild(fixWhyWrap);
    var fixActions = el('div', 'cr-actions');
    var fixCheckBtn = button('Check fix', 'cr-check', function () { submitFix(); });
    var fixRevealBtn = button('Show the fix', 'cr-reveal', function () { submitFixReveal(); });
    fixActions.append(fixCheckBtn, fixRevealBtn);
    fixSection.appendChild(fixActions);
    var fixResult = el('div', 'cr-result');
    fixResult.hidden = true;
    fixResult.setAttribute('role', 'status');
    fixResult.setAttribute('aria-live', 'polite');
    var fixVerdict = el('strong', 'cr-verdict');
    var fixFeedback = el('p', 'cr-feedback-text');
    fixResult.append(fixVerdict, fixFeedback);
    fixSection.appendChild(fixResult);
    card.appendChild(fixSection);
    var dirtyFix = false;

    // Footer loop controls
    var footer = el('div', 'cr2-footer');
    footer.hidden = true;
    var anotherBtn = button('Another one', 'cr2-footer-btn', function () { loopAsk('another'); });
    var twinBtn = button('Try a twin', 'cr2-footer-btn', function () { loopAsk('twin'); });
    var harderBtn = button('Harder', 'cr2-footer-btn', function () { loopAsk('harder'); });
    var easierBtn = button('Easier', 'cr2-footer-btn', function () { loopAsk('easier'); });
    var switchBtn = button('Switch language', 'cr2-footer-btn', function () { showLanguageSwitch = !showLanguageSwitch; paint(); });
    var stopBtn = button('Stop', 'cr2-footer-btn', function () { stopped = true; renderLanguageSwitch(); paint(); });
    footer.append(anotherBtn, twinBtn, harderBtn, easierBtn, switchBtn, stopBtn);
    card.appendChild(footer);
    var langSwitchWrap = el('div', 'cr2-lang-switch');
    langSwitchWrap.hidden = true;
    card.appendChild(langSwitchWrap);
    var reportRow = el('div', 'cr2-report-row');
    var reportBtn = button('Report a wrong snippet', 'cr2-report-link', function () {
      if (state.reported || busy) return;
      if (!state.status) { toast('Try the check before reporting it.'); return; }
      postReview({ action: 'report', report_kind: state.fix_reason === 'unmatched' ? 'fix_dispute' : 'wrong_snippet', report_note: '' }, function (d) {
        if (d && d.ok) { toast('Reported. Thanks for flagging it.'); }
      });
    });
    reportRow.appendChild(reportBtn);
    card.appendChild(reportRow);

    // ---- Local helpers ----
    function judgeActive() {
      return state.stage === 'judge' && !isLocked(state);
    }
    function isFixBlock() {
      if (block.task === 'fix') return true;
      if (state.stage === 'fix' && state.status === 'solved') return true;
      if (state.stage === 'done' && (state.fix_ok || state.fix_seen)) return true;
      return block.verdict === 'buggy' && !!(block.fix || (block.fix_options && block.fix_options.length));
    }
    function fixStageActive() {
      return state.stage === 'fix' && !isLocked(state) && isFixBlock();
    }
    function loopLanguage() {
      return block.language || 'Python';
    }
    function loopTaskLabel() {
      return block.task === 'fix' ? 'fix' : 'check';
    }
    function loopAsk(kind) {
      var lang = loopLanguage();
      var task = loopTaskLabel();
      var level = block.difficulty || 'core';
      var family = block.bug_family && block.bug_family !== 'none' && block.bug_family !== 'legacy_unknown' ? block.bug_family : '';
      if (kind === 'twin') {
        ask('Give me a twin ' + lang + ' practice code ' + task + ', ' + level + ' level' + (family ? ', ' + family + ' bug family.' : '.'));
      } else if (kind === 'another') {
        ask('Give me another ' + lang + ' practice code ' + task + ', ' + level + ' level.');
      } else if (kind === 'harder') {
        ask('Give me a harder ' + lang + ' practice code ' + task + '.');
      } else if (kind === 'easier') {
        ask('Give me an easier ' + lang + ' practice code ' + task + '.');
      }
    }
    function renderLanguageSwitch() {
      langSwitchWrap.textContent = '';
      langSwitchWrap.hidden = !showLanguageSwitch;
      if (!showLanguageSwitch) return;
      langSwitchWrap.appendChild(el('span', 'cr2-mini-label', 'Check another language:'));
      var holder = el('div', 'cr2-lang-switch-list');
      langSwitchWrap.appendChild(holder);
      function fill(list) {
        holder.textContent = '';
        list.forEach(function (lg) {
          holder.appendChild(button(lg, 'cr2-lang-chip', function () {
            verifySet({ lang: lg, level: block.difficulty || 'core', persist: true }).then(function () {
              showLanguageSwitch = false;
              ask('Give me a ' + lg + ' practice code check.');
            });
          }));
        });
        holder.appendChild(button('Surprise me', 'cr2-lang-chip', function () {
          verifySet({ lang: 'mix', level: block.difficulty || 'core', persist: true }).then(function () {
            showLanguageSwitch = false;
            ask('Give me a practice code check, surprise me.');
          });
        }));
      }
      if (langCache.length) fill(langCache);
      else {
        holder.appendChild(el('span', 'cr2-mini-label', 'Loading languages...'));
        loadLanguages().then(function (list) {
          if (showLanguageSwitch && langSwitchWrap.isConnected !== false) fill(list);
        });
      }
    }
    function markRange(a, b) {
      var s = Math.min(a, b), e = Math.max(a, b);
      markedSet = new Set();
      for (var i = s; i <= e; i++) markedSet.add(i);
      anchor = s;
      if (state.status === 'wrong') dirty = true;
      paint();
    }
    function toggleLine(n) {
      if (choice !== 'buggy') return;
      if (markedSet.size === 0) {
        markedSet = new Set([n]);
        anchor = n;
      } else if (markedSet.size === 1 && markedSet.has(n) && anchor === n) {
        markedSet = new Set();
        anchor = null;
      } else if (anchor !== null && anchor !== n) {
        var s = Math.min(anchor, n), e = Math.max(anchor, n);
        markedSet = new Set();
        for (var i = s; i <= e; i++) markedSet.add(i);
        anchor = null;
      } else if (markedSet.has(n)) {
        markedSet.delete(n);
        anchor = n;
      } else {
        markedSet = new Set([n]);
        anchor = n;
      }
      if (state.status === 'wrong') dirty = true;
      paint();
    }
    function setChoice(c) {
      if (!judgeActive() || busy) return;
      choice = c;
      dirty = state.status === 'wrong';
      if (c !== 'buggy') {
        // keep current marks visible only if returning to buggy; sound clears marks
        markedSet = new Set();
        anchor = null;
      }
      paint();
    }
    var helpId = 'cr2-check-help-' + (window.__cr2Seq = (window.__cr2Seq || 0) + 1);
    function updateCheckEnabled() {
      var can = judgeActive() && !busy && (choice === 'buggy' || choice === 'sound') && words(explanationValue).length >= 3;
      if (choice === 'buggy') can = can && markedSet.size >= 1 && markedSet.size <= block.lines.length;
      checkBtn.disabled = !can;
      checkBtn.textContent = state.attempts > 0 && state.status === 'wrong' ? 'Check again' : 'Check my review';
      var why = '';
      if (choice === 'unsure') why = 'Pick Looks right or Has a bug first, or use a hint or Park it.';
      else if (choice !== 'buggy' && choice !== 'sound') why = 'Choose Looks right or Has a bug first.';
      else if (choice === 'buggy' && !markedSet.size) why = 'Select the line or range that must change.';
      else if (words(explanationValue).length < 3) why = 'Add a reason of at least three words.';
      checkBtn.setAttribute('aria-describedby', helpId);
      var helpEl = document.getElementById(helpId);
      if (!helpEl) { helpEl = el('p', 'cr2-check-help'); helpEl.id = helpId; markRow.appendChild(helpEl); }
      helpEl.textContent = why;
      helpEl.hidden = !why;
      return can;
    }
    function updateFixEnabled() {
      var can = fixStageActive() && !busy;
      if (activeMode === 'choice') can = can && !!selectedFix;
      else if (activeMode === 'edit') can = can && fixEditValue.trim().length >= 1;
      else if (activeMode === 'say') can = can && fixSayValue.trim().length >= 2;
      fixCheckBtn.disabled = !can;
      fixCheckBtn.textContent = state.fix_attempts > 0 && state.fix_pass === false ? 'Check again' : 'Check fix';
      fixRevealBtn.disabled = !fixStageActive() || busy;
      fixCheckBtn.hidden = !fixStageActive();
      fixRevealBtn.hidden = !fixStageActive();
      fixActions.hidden = !fixStageActive();
    }
    function paintLines() {
      var expected = expectedLineSet(block);
      var expectedSet = new Set(expected);
      var locked = isLocked(state);
      var judgeSolved = locked || state.status === 'solved' || state.status === 'revealed';
      var active = judgeActive();
      lineBtns.forEach(function (b, i) {
        var n = i + 1;
        var marked = markedSet.has(n);
        var isExpected = judgeSolved && expectedSet.has(n);
        var isWrongMark = judgeSolved && marked && !expectedSet.has(n);
        var disabled = !active || choice !== 'buggy' || busy;
        b.disabled = disabled;
        b.tabIndex = (!disabled && i === focusIdx) ? 0 : -1;
        b.classList.toggle('is-marked', marked && !judgeSolved);
        b.classList.toggle('is-correct', isExpected);
        b.classList.toggle('is-wrong-mark', isWrongMark);
        b.setAttribute('aria-pressed', (judgeSolved ? (isExpected || marked) : marked) ? 'true' : 'false');
        var ind = lineIndent(block.lines[i]);
        var label = 'Line ' + n + ' of ' + block.lines.length + ', indent ' + ind + ': ' + String(block.lines[i] || '').trim();
        if (judgeSolved && isExpected) label += ', bug line';
        else if (marked) label += ', marked';
        if (active && choice === 'buggy') label += ', toggle mark';
        b.setAttribute('aria-label', label);
      });
      if (!lineBtns.some(function (b) { return b.tabIndex === 0; })) {
        for (var li = 0; li < lineBtns.length; li++) {
          if (!lineBtns[li].disabled) { lineBtns[li].tabIndex = 0; focusIdx = li; break; }
        }
      }
      // Ensure one line keeps tabbable if not disabled? Disabled buttons are skipped; scroller remains.
    }
    function paintJudgeSolution() {
      var showSol = (state.stage === 'done' && (state.status === 'solved' || state.status === 'revealed')) ||
        (state.task === 'fix' && state.stage === 'fix' && state.status === 'solved');
      solution.hidden = !showSol;
      if (!showSol) return;
      var hasExplain = !!block.explanation;
      solWhy.box.hidden = !hasExplain;
      if (hasExplain) richText(solWhy.body, block.explanation);
      var points = block.key_points || [];
      solPoints.box.hidden = !points.length;
      if (points.length) {
        solPoints.body.textContent = '';
        var coveredList = (judgeFeedback && Array.isArray(judgeFeedback.covered)) ? judgeFeedback.covered : [];
        var missedList = (judgeFeedback && Array.isArray(judgeFeedback.missed)) ? judgeFeedback.missed : [];
        points.forEach(function (p) {
          var statusCls = coveredList.indexOf(p) >= 0 ? ' is-covered' : (missedList.indexOf(p) >= 0 ? ' is-missed' : '');
          var row = el('div', 'cr2-key-row' + statusCls);
          var dot = el('span', 'cr2-key-dot', coveredList.indexOf(p) >= 0 ? 'hit' : (missedList.indexOf(p) >= 0 ? 'gap' : ''));
          row.append(dot, el('span', '', p));
          solPoints.body.appendChild(row);
        });
      }
      var solFbText = '';
      if (judgeFeedback && typeof judgeFeedback.score === 'number') {
        solFbText = 'Your reason matched ' + judgeFeedback.score + '% of the key ideas.';
        if (judgeFeedback.missed && judgeFeedback.missed.length) solFbText += ' Marked gaps below show what to add.';
      } else if (typeof state.explain_score === 'number' && state.explain_score > 0) {
        solFbText = 'Your reason matched ' + state.explain_score + '% of the key ideas.';
      }
      solFeedback.hidden = !solFbText;
      solFeedback.textContent = solFbText;
      var showFix = followFixVisible();
      solFix.box.hidden = !(showFix && block.fix);
      if (showFix && block.fix) solFix.body.textContent = String(block.fix);
      var fpts = block.fix_points || [];
      solFixPoints.box.hidden = !(showFix && fpts.length);
      if (showFix && fpts.length) {
        solFixPoints.body.textContent = '';
        fpts.forEach(function (p) {
          var row = el('div', 'cr2-key-row');
          row.append(el('span', 'cr2-key-dot', ''), el('span', '', p));
          solFixPoints.body.appendChild(row);
        });
      }
      var checks = block.checks || [];
      solChecks.box.hidden = !checks.length || !(state.stage === 'done' || state.stage === 'fix');
      if (checks.length && (state.stage === 'done' || state.stage === 'fix')) {
        solChecks.body.textContent = '';
        checks.slice(0, 4).forEach(function (c) {
          if (!c) return;
          var row = el('div', 'cr2-key-row');
          row.append(el('span', 'cr2-key-dot', ''), el('code', '', String(c.input || '') + ' -> ' + String(c.expected || '')));
          solChecks.body.appendChild(row);
        });
      }
    }
    function followFixVisible() {
      if (block.verdict === 'sound') return false;
      if (state.stage === 'done' && (state.status === 'solved' || state.status === 'revealed')) return true;
      if (block.task !== 'fix' && state.stage === 'judge' && state.status === 'solved') return true;
      return false;
    }
    function richText(node, text) {
      node.textContent = '';
      try { if (window.ZivoRich && typeof window.ZivoRich.renderInto === 'function') { window.ZivoRich.renderInto(node, String(text || ''), { autolink: false }); return; } } catch (e) {}
      node.textContent = String(text || '');
    }
    function paintFix() {
      var isFix = isFixBlock();
      fixSection.hidden = !isFix || state.stage === 'judge';
      if (!isFix || state.stage === 'judge') return;
      var active = fixStageActive();
      var locked = isLocked(state);
      var done = state.stage === 'done';
      var revealSeen = state.fix_seen || st_revealed_fix();
      if (fixOptionBtns.length !== (block.fix_options || []).length) rebuildFixOptions();
      var hasOptions = !!(block.fix_options && block.fix_options.length);
      fixHeading.textContent = done ? (state.fix_ok ? 'Fix accepted.' : (revealSeen ? 'Fix revealed.' : 'Fix complete.')) : (hasOptions ? 'Now fix it - pick the smallest repair.' : 'Now fix the buggy line.');
      fixHeading.hidden = false;
      fixOptionsList.hidden = !hasOptions || !!revealSeen;
      fixOptionBtns.forEach(function (entry) {
        var opt = entry.opt;
        var sel = selectedFix === opt.id || (state.fix_choice || '') === opt.id;
        entry.el.disabled = !active || busy;
        entry.el.classList.toggle('is-selected', sel && activeMode === 'choice');
        entry.el.classList.toggle('is-wrong', sel && state.fix_pass === false && state.fix_choice === opt.id && activeMode === 'choice');
        entry.el.classList.toggle('is-correct', sel && state.fix_ok && state.fix_choice === opt.id);
        entry.el.setAttribute('aria-pressed', sel ? 'true' : 'false');
      });
      editToggleBtn.disabled = !active || busy;
      editToggleBtn.hidden = !hasOptions;
      sayToggleBtn.disabled = !active || busy;
      fixHintBtn.disabled = !active || busy || !(block.fix_hints && block.fix_hints.length);
      editToggleBtn.setAttribute('aria-pressed', activeMode === 'edit' ? 'true' : 'false');
      sayToggleBtn.setAttribute('aria-pressed', activeMode === 'say' ? 'true' : 'false');
      fixEditWrap.hidden = activeMode !== 'edit' || !active;
      fixSayWrap.hidden = activeMode !== 'say' || !active;
      fixWhyWrap.hidden = !active || revealSeen;
      fixHintText.hidden = !(showFixHint && active && block.fix_hints && block.fix_hints.length);
      var hint = block.fix_hints && block.fix_hints.length ? block.fix_hints[Math.max(0, Math.min(block.fix_hints.length - 1, fixHintRung - 1))] : '';
      if (hint) fixHintText.textContent = 'Hint ' + fixHintRung + ': ' + hint;
      updateFixEnabled();
      var fc = fixCopy(block, state, lastFeedback);
      fixResult.hidden = !fc || dirtyFix;
      if (fc && !dirtyFix) {
        fixResult.className = 'cr-result ' + (fc.cls || '');
        fixVerdict.textContent = fc.title;
        fixFeedback.textContent = fc.text;
      }
    }
    function st_revealed_fix() {
      return state.status === 'revealed' && state.stage === 'done' && block.task === 'fix';
    }
    function paintWitness() {
      var show = !!lastWitness && state.status === 'wrong' && state.stage === 'judge' && !dirty;
      witnessWrap.hidden = !show;
      if (!show) return;
      witnessBtn.textContent = showWitness ? 'Hide check input' : 'Show one check input';
      witnessBtn.setAttribute('aria-expanded', showWitness ? 'true' : 'false');
      witnessText.hidden = !showWitness;
      witnessText.textContent = showWitness ? ('Try input ' + String(lastWitness.input || '') + ' -> expected ' + String(lastWitness.expected || '') + '.') : '';
    }
    function paint() {
      var locked = isLocked(state);
      var active = judgeActive();
      var resultInfo = dirty ? null : resultCopy(block, state);
      var showResult = !!resultInfo;
      // verdict controls
      vRight.disabled = !active || busy;
      vBug.disabled = !active || busy;
      vNot.disabled = !active || busy;
      vRight.classList.toggle('is-chosen', choice === 'sound');
      vBug.classList.toggle('is-chosen', choice === 'buggy');
      vNot.classList.toggle('is-chosen', choice === 'unsure');
      vRight.setAttribute('aria-pressed', choice === 'sound' ? 'true' : 'false');
      vBug.setAttribute('aria-pressed', choice === 'buggy' ? 'true' : 'false');
      vNot.setAttribute('aria-pressed', choice === 'unsure' ? 'true' : 'false');
      confBtns.forEach(function (b) {
        b.el.disabled = !active || busy;
        b.el.classList.toggle('is-chosen', confidence === b.key);
        b.el.setAttribute('aria-pressed', confidence === b.key ? 'true' : 'false');
      });
      verdictRow.hidden = !active && !state.status;
      confRow.hidden = !active && !state.status;
      notSurePanel.hidden = choice !== 'unsure' || !active;
      if (choice === 'unsure') {
        if (showHint && block.hint) notSureText.textContent = 'Hint: ' + block.hint;
        else if (showHint) notSureText.textContent = 'Read the contract again and check which line breaks it.';
        else if (showTrace && block.trace_cases && block.trace_cases.length) notSureText.textContent = 'Trace the sample input below one line at a time.';
        else if (showTrace) notSureText.textContent = (block.hint ? 'Hint: ' + block.hint + ' ' : '') + 'Trace one small input line by line: after each line write the variable values, then compare the final value with the contract.';
        else notSureText.textContent = 'It is fine to be unsure. Ask for one hint, read a plain description of the code, or come back later.';
      }
      // code lines
      paintLines();
      // mark status
      if (locked) {
        if (block.verdict === 'sound') markStatus.textContent = 'No bug - this code is sound.';
        else if (block.verdict === 'buggy') markStatus.textContent = 'Bug: ' + (block.line ? (block.line === (block.line_end || block.line) ? 'line ' + block.line : 'lines ' + block.line + '-' + (block.line_end || block.line)) : 'marked line') + '.';
        else markStatus.textContent = 'Review complete.';
        markStatus.className = 'cr-mark-status is-good';
      } else if (state.stage === 'fix') {
        markStatus.textContent = 'Verdict correct - finish the fix below.';
        markStatus.className = 'cr-mark-status is-good';
      } else if (choice === 'buggy') {
        if (markedSet.size) { markStatus.textContent = 'Marked: ' + linesLabel(markedSet) + '.'; markStatus.className = 'cr-mark-status is-set'; }
        else { markStatus.textContent = 'Select the line or range that must change.'; markStatus.className = 'cr-mark-status'; }
      } else if (choice === 'sound') {
        markStatus.textContent = 'No lines needed - explain why the code is sound.'; markStatus.className = 'cr-mark-status';
      } else if (choice === 'unsure') {
        markStatus.textContent = 'Pick a verdict, ask for a hint, or park this check.'; markStatus.className = 'cr-mark-status';
      } else {
        markStatus.textContent = 'Choose Looks right or Has a bug, then explain why.'; markStatus.className = 'cr-mark-status';
      }
      clearBtn.hidden = locked || !markedSet.size || choice !== 'buggy' || busy;
      // reasoning
      reasonLabel.textContent = choice === 'sound' ? 'Why is the code sound?' : (choice === 'buggy' ? 'What goes wrong, and what should happen instead?' : 'Explain your verdict');
      ta.disabled = locked || busy || !(active || state.status === 'wrong');
      if (ta.value !== explanationValue) ta.value = explanationValue;
      micBtn.disabled = locked || busy;
      micBtn.hidden = !active;
      // actions
      actions.hidden = locked || state.stage === 'fix';
      revealBtn.disabled = busy || locked;
      revealBtn.textContent = state.stage === 'fix' ? 'Show the fix' : 'Show answer';
      updateCheckEnabled();
      // result
      result.hidden = !showResult;
      if (showResult) {
        result.className = 'cr-result' + (resultInfo.cls ? ' ' + resultInfo.cls : '');
        verdictEl.textContent = resultInfo.title;
        feedbackEl.textContent = resultInfo.text;
        var hintText = state.status === 'wrong' && state.reason ? (block.hint || 'Read the contract again and check which line or reason is missing.') : '';
        resultHint.textContent = hintText ? 'Hint: ' + hintText : '';
        resultHint.hidden = !hintText;
        var detailBits = [];
        if (judgeFeedback) {
          if (state.reason === 'missing_reason' && judgeFeedback.covered && judgeFeedback.covered.length) {
            detailBits.push('You already named: ' + judgeFeedback.covered.slice(0, 2).join('; ') + '.');
          }
          if (judgeFeedback.missed_count) {
            detailBits.push(judgeFeedback.missed_count + ' key idea' + (judgeFeedback.missed_count === 1 ? '' : 's') + ' still missing.');
          } else if (state.status === 'solved' && !state.fix_ok && typeof judgeFeedback.score === 'number') {
            detailBits.push('Reason match: ' + judgeFeedback.score + '%.');
          }
        }
        resultDetail.textContent = detailBits.join(' ');
        resultDetail.hidden = !detailBits.length;
      }
      paintWitness();
      paintTrace();
      paintJudgeSolution();
      paintFix();
      renderLanguageSwitch();
      var canLoop = !!(state.status || state.stage !== 'judge' || stopped);
      footer.hidden = !(canLoop && !stopped);
      reportRow.hidden = !state.status || state.reported;
      if (state.reported) {
        reportBtn.textContent = 'Reported - thank you';
        reportBtn.disabled = true;
      }
      errorEl.hidden = !errorEl.textContent;
      requestAnimationFrame(syncReasonHeight);
    }

    // ---- Network actions ----
    function postReview(payload, onOk) {
      if (busy) return;
      if (messageId === null || messageId === undefined || !sessionId) {
        errorEl.textContent = 'Save this turn in a chat before checking the code.';
        paint();
        return;
      }
      busy = true;
      errorEl.textContent = '';
      errorEl.hidden = true;
      paint();
      var body = Object.assign({
        session_id: sessionId, message_id: Number(messageId), block_index: blockIndex
      }, payload);
      fetch('/api/code_review', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d || {} }; });
      }).then(function (res) {
        busy = false;
        if (!res.ok || !res.data.ok) {
          errorEl.textContent = (res.data && res.data.error) ? String(res.data.error) : 'Could not save that check right now. Try again.';
          errorEl.hidden = false;
          paint();
          return;
        }
        var d = res.data;
        if (d.solution) mergeSolution(block, d.solution);
        if (d.fix_feedback) lastFeedback = String(d.fix_feedback);
        if (d.judge_feedback && typeof d.judge_feedback === 'object') judgeFeedback = d.judge_feedback;
        lastWitness = (d.witness && d.witness.input) ? d.witness : null;
        showWitness = false;
        state = normalizeState(d.state, block);
        if (d.state && d.state.task) state.task = d.state.task;
        if (typeof d.state.fix_pass === 'boolean') state.fix_pass = d.state.fix_pass;
        if (typeof d.state.fix_ok === 'boolean') state.fix_ok = d.state.fix_ok;
        if (d.state.fix_seen) state.fix_seen = true;
        if (d.state.stage) state.stage = d.state.stage;
        if (d.state.status) state.status = d.state.status;
        if (d.state.reason) state.reason = d.state.reason;
        if (d.state.stage_reason) state.stage_reason = d.state.stage_reason;
        if (typeof d.state.fix_reason === 'string') state.fix_reason = d.state.fix_reason;
        if (typeof d.state.fix_score === 'number') state.fix_score = d.state.fix_score;
        if (typeof d.state.fix_choice === 'string') state.fix_choice = d.state.fix_choice;
        if (typeof d.state.fix_hint_rung === 'number') state.fix_hint_rung = d.state.fix_hint_rung;
        if (d.state.trail) state.trail = d.state.trail;
        if (d.state.reported) state.reported = true;
        choice = state.verdict_choice || choice;
        confidence = state.confidence || '';
        markedSet = new Set(state.marked || []);
        explanationValue = state.explanation || '';
        selectedFix = state.fix_choice || selectedFix;
        if (state.fix_mode === 'edit') { activeMode = 'edit'; fixEditValue = state.fix_input || fixEditValue; }
        else if (state.fix_mode === 'say') { activeMode = 'say'; fixSayValue = state.fix_input || fixSayValue; }
        if (body.action === 'check') dirty = false;
        if (body.action === 'fix') dirtyFix = false;
        if (state.status === 'revealed') dirty = false;
        paint();
        if (typeof onOk === 'function') { try { onOk(d); } catch (e) {} }
        if (body.action === 'check' || body.action === 'fix' || body.action === 'reveal') {
          try { result.focus({ preventScroll: true }); } catch (e) {}
        }
      }).catch(function () {
        busy = false;
        errorEl.textContent = 'Could not reach the server. Your draft is still here; try again.';
        errorEl.hidden = false;
        paint();
      });
    }
    function submitJudge() {
      if (busy || !updateCheckEnabled()) return;
      postReview({
        action: 'check', verdict_choice: choice, marked: Array.from(markedSet), explanation: explanationValue,
        confidence: confidence, help: { hint_used: hintUsed }
      });
    }
    function submitReveal() {
      if (busy) return;
      if (state.stage === 'fix') { submitFixReveal(); return; }
      postReview({
        action: 'reveal', verdict_choice: choice === 'sound' || choice === 'buggy' ? choice : undefined,
        marked: Array.from(markedSet), explanation: explanationValue, confidence: confidence,
        help: { hint_used: hintUsed }
      });
    }
    function submitFix() {
      if (!fixStageActive() || busy) return;
      updateFixEnabled();
      if (fixCheckBtn.disabled) return;
      var payload = { action: 'fix', fix_mode: activeMode, confidence: '', help: { fix_hint_rung: fixHintRung, hint_used: hintUsed } };
      if (activeMode === 'choice') payload.fix_choice = selectedFix;
      else if (activeMode === 'edit') payload.fix_input = fixEditValue.trim();
      else payload.fix_input = fixSayValue.trim();
      if (fixWhyInput.value.trim()) payload.fix_explanation = fixWhyInput.value.trim();
      postReview(payload);
    }
    function submitFixReveal() {
      if (busy || !fixStageActive()) return;
      postReview({ action: 'reveal', help: { fix_hint_rung: fixHintRung, hint_used: hintUsed } });
    }
    function speakFix() {
      if (!(ZL && typeof ZL.recordSpeech === 'function')) { toast('Voice input is not available here. Type the fix.'); return; }
      toast('Say the fix in your own words, then edit before checking.');
      ZL.recordSpeech({
        onFinal: function (text) { fixSayValue = String(text || '').trim(); fixSayInput.value = fixSayValue; if (state.fix_reason) dirtyFix = true; paint(); },
        onDone: function (text) { if (text) { fixSayValue = String(text || '').trim(); fixSayInput.value = fixSayValue; } paint(); }
      });
    }
    ta.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); submitJudge(); }
    });
    ta.addEventListener('input', function () {
      explanationValue = ta.value;
      if (state.status === 'wrong') dirty = true;
      syncReasonHeight();
      updateCheckEnabled();
    });
    fixWhyInput.addEventListener('input', function () {});
    fixWhyInput.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); submitFix(); }
    });
    card._cr2State = state;
    paint();
    return card;
  }

  // -----------------------------------------------------------------------
  // Composer language chooser + starter button + send interception
  // -----------------------------------------------------------------------
  function verifySet(payload) {
    return api('verify_set', payload || {}).then(function (d) {
      if (d && d.state && ZL) {
        try { if (ZL.__setState) ZL.__setState(d.state); } catch (e) {}
      }
      if (d && d.prefs && ZL) {
        try { ZL.prefs = Object.assign({}, ZL.prefs || {}, d.prefs); } catch (e) {}
      }
      if (d && d.code && ZL) {
        try {
          var p = Object.assign({}, ZL.prefs || {});
          p.code = d.code;
          ZL.prefs = p;
        } catch (e) {}
      }
      return d || {};
    });
  }
  function openChooser(opts) {
    opts = opts || {};
    closeChooser();
    var wrap = document.querySelector('.composer-wrap') || document.querySelector('.composer') || document.body;
    var panel = el('div', 'cr2-chooser');
    panel.id = 'zl-verify-chooser';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', 'Code check options');
    var head = el('div', 'cr2-chooser-head');
    head.appendChild(el('strong', '', opts.sense ? 'Code Sense: pick a language' : (opts.pendingText ? 'Which language should the snippet be in?' : 'Check code')));
    panel.appendChild(head);
    panel.appendChild(el('p', 'cr2-chooser-note', 'All LeetCode languages. Each card is checked before it reaches you.'));
    var state = { lang: '', level: (opts.level || 'core') };
    var prefs = currentPrefs();
    var cp = prefs && prefs.code && typeof prefs.code === 'object' ? prefs.code : {};
    if (cp.lang === 'mix') state.lang = 'mix';
    else if (typeof cp.lang === 'string' && cp.lang) state.lang = cp.lang;
    if (LEVELS.indexOf(cp.level) >= 0) state.level = cp.level;
    var allLangs = [];
    var filterValue = '';
    var filterInput = el('input', 'cr2-lang-filter');
    filterInput.type = 'search';
    filterInput.placeholder = 'Filter languages';
    filterInput.setAttribute('aria-label', 'Filter languages');
    filterInput.autocomplete = 'off';
    filterInput.spellcheck = false;
    filterInput.hidden = true;
    var langRow = el('div', 'cr2-chooser-langs');
    langRow.setAttribute('role', 'group');
    langRow.setAttribute('aria-label', 'Language');
    panel.appendChild(filterInput);
    panel.appendChild(langRow);
    var levelRow = el('div', 'cr2-chooser-row');
    var langBtns = [];
    var levelBtns = [];
    LEVELS.forEach(function (lv) {
      var b = button(LEVEL_LABELS[lv], 'cr2-chooser-chip', function () {
        state.level = lv;
        syncChips();
      }, { 'aria-pressed': 'false' });
      levelBtns.push({ key: lv, el: b });
      levelRow.appendChild(b);
    });
    panel.appendChild(levelRow);
    function ensureValidLang() {
      if (!allLangs.length) return;
      if (state.lang !== 'mix' && allLangs.indexOf(state.lang) < 0) {
        state.lang = allLangs.indexOf('Python') >= 0 ? 'Python' : allLangs[0];
      }
    }
    function buildLangChips() {
      langRow.textContent = '';
      langBtns = [];
      var q = filterValue.trim().toLowerCase();
      var shown = allLangs.filter(function (lg) { return !q || lg.toLowerCase().indexOf(q) >= 0; });
      shown.forEach(function (lg) {
        var b = button(lg, 'cr2-chooser-chip', function () {
          state.lang = lg;
          syncChips();
        }, { 'aria-pressed': 'false', 'data-lang': lg });
        langBtns.push({ key: lg, el: b });
        langRow.appendChild(b);
      });
      var mixBtn = button('Surprise me', 'cr2-chooser-chip', function () {
        state.lang = 'mix';
        syncChips();
      }, { 'aria-pressed': 'false', 'data-lang': 'mix' });
      langBtns.push({ key: 'mix', el: mixBtn });
      langRow.appendChild(mixBtn);
      if (!shown.length) langRow.insertBefore(el('span', 'cr2-chooser-empty', 'No language matches that filter.'), mixBtn);
      syncChips();
    }
    function applyLanguages(list) {
      allLangs = Array.isArray(list) ? list.slice() : [];
      ensureValidLang();
      filterInput.hidden = allLangs.length <= 8;
      buildLangChips();
    }
    function syncChips() {
      langBtns.forEach(function (x) { x.el.classList.toggle('is-chosen', x.key === state.lang); x.el.setAttribute('aria-pressed', x.key === state.lang ? 'true' : 'false'); });
      levelBtns.forEach(function (x) { x.el.classList.toggle('is-chosen', x.key === state.level); x.el.setAttribute('aria-pressed', x.key === state.level ? 'true' : 'false'); });
    }
    filterInput.addEventListener('input', function () { filterValue = filterInput.value || ''; buildLangChips(); });
    if (langCache.length) applyLanguages(langCache);
    else {
      langRow.appendChild(el('span', 'cr2-chooser-loading', 'Loading languages...'));
      loadLanguages().then(function (list) {
        if (!document.getElementById('zl-verify-chooser')) return;
        if (list.length) applyLanguages(list);
        else langRow.textContent = 'Could not load languages. Check your connection and reopen this panel.';
      });
    }
    var choose = function (task) {
      ensureValidLang();
      if (state.lang !== 'mix' && !state.lang && allLangs.length) state.lang = allLangs[0];
      var lang = state.lang || 'Python';
      return verifySet({ lang: lang, level: state.level, persist: true }).then(function () {
        closeChooser();
        if (opts.sense) {
          codeSenseLaunch(lang);
        } else if (opts.pendingText) {
          pendingBypass = true;
          var inp = document.getElementById('input');
          if (inp && !inp.value.trim()) inp.value = opts.pendingText;
          try { if (typeof window.submitFromInput === 'function') window.submitFromInput(); } catch (e) {}
          setTimeout(function () { pendingBypass = false; }, 40);
        } else if (task === 'fix') {
          ask('Give me a ' + (lang === 'mix' ? '' : lang + ' ') + 'practice code fix.');
        } else {
          ask('Give me a ' + (lang === 'mix' ? '' : lang + ' ') + 'practice code check.');
        }
      });
    };
    if (!opts.pendingText && !opts.sense) {
      var actionRow = el('div', 'cr2-chooser-actions');
      actionRow.appendChild(button('Check code', 'cr2-chooser-go is-primary', function () { choose('check'); }));
      actionRow.appendChild(button('Fix the code', 'cr2-chooser-go', function () { choose('fix'); }));
      panel.appendChild(actionRow);
    } else if (opts.sense) {
      var actionRowSense = el('div', 'cr2-chooser-actions');
      actionRowSense.appendChild(button('Start Code Sense', 'cr2-chooser-go is-primary', function () { choose('check'); }));
      actionRowSense.appendChild(button('Cancel', 'cr2-chooser-link', function () { closeChooser(); }));
      panel.appendChild(actionRowSense);
    } else {
      var actionRow2 = el('div', 'cr2-chooser-actions');
      actionRow2.appendChild(button('Use this language', 'cr2-chooser-go is-primary', function () { choose('check'); }));
      actionRow2.appendChild(button('Cancel', 'cr2-chooser-link', function () { closeChooser(); }));
      panel.appendChild(actionRow2);
    }
    panel.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') { ev.stopPropagation(); closeChooser(); } });
    wrap.appendChild(panel);
    syncChips();
    try { var first = panel.querySelector('button'); if (first) first.focus(); } catch (e) {}
  }
  function closeChooser() {
    var old = document.getElementById('zl-verify-chooser');
    if (old && old.parentNode) old.parentNode.removeChild(old);
  }
  var pendingBypass = false;
  function codeIntent(text) {
    return !!String(text || '').trim() && VERIFY_INTENT_RE.test(String(text || ''));
  }
  function ensureComposerButton() {
    try {
      if (!document.body || (document.body.dataset.page && document.body.dataset.page !== 'tutor')) return;
      if (document.getElementById('zl-verify-btn')) return;
      var comp = document.querySelector('.composer');
      var tools = document.getElementById('zl-tools-btn');
      if (!comp || !tools) return;
      var vb = button('', 'zl-tools-btn zl-verify-btn', function (ev) {
        ev.stopPropagation();
        openChooser({});
      }, { 'aria-label': 'Check code', title: 'Generate a code check or fix task', id: 'zl-verify-btn', 'aria-haspopup': 'dialog' });
      vb.type = 'button';
      var ico = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      ico.setAttribute('class', 'zl-comp-ico');
      ico.setAttribute('viewBox', '0 0 24 24');
      ico.setAttribute('fill', 'none');
      ico.setAttribute('stroke', 'currentColor');
      ico.setAttribute('stroke-width', '1.85');
      ico.setAttribute('stroke-linecap', 'round');
      ico.setAttribute('stroke-linejoin', 'round');
      ico.setAttribute('aria-hidden', 'true');
      var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M8.5 8 4.5 12l4 4M15.5 8l4 4-4 4M13.2 6l-2.4 12');
      ico.appendChild(path);
      vb.appendChild(ico);
      vb.appendChild(el('span', 'zl-comp-label', 'Check code'));
      tools.parentNode.insertBefore(vb, tools);
    } catch (e) {}
  }
  function interceptSend() {
    try {
      var send = document.getElementById('sendBtn');
      if (send && !send.__zlVerifyHooked) {
        send.__zlVerifyHooked = true;
        send.addEventListener('click', function (ev) {
          if (pendingBypass) return;
          if (shouldAskLanguage()) {
            ev.preventDefault(); ev.stopImmediatePropagation();
          }
        }, true);
      }
      var inp = document.getElementById('input');
      if (inp && !inp.__zlVerifyHooked) {
        inp.__zlVerifyHooked = true;
        inp.addEventListener('keydown', function (ev) {
          if (ev.key !== 'Enter' || ev.shiftKey || pendingBypass) return;
          if (shouldAskLanguage()) { ev.preventDefault(); ev.stopImmediatePropagation(); }
        }, true);
      }
    } catch (e) {}
  }
  function shouldAskLanguage() {
    var inp = document.getElementById('input');
    var text = inp ? String(inp.value || '').trim() : '';
    if (!text || !codeIntent(text)) return false;
    // Explicit language or pasted code should reach the server directly. The server
    // can infer language, ask for missing code, or review a pasted snippet.
    if (hasPastedCode(text) || textNamesLanguage(text)) return false;
    // Deictic "check this code" with no snippet: let the server ask for the code
    // instead of opening a practice-language chooser.
    if (!PRACTICE_RE.test(text)) return false;
    var prefs = currentPrefs();
    var code = prefs && prefs.code && typeof prefs.code === 'object' ? prefs.code : {};
    if (code.lang) return false;
    openChooser({ pendingText: text, level: code.level || 'core' });
    return true;
  }
  function mountLanguageAsk(row, opts) {
    try {
      if (!row || !opts) return;
      if (!opts.history && senseAwaiting && senseGet()) {
        senseAwaiting = false;
        var sfooter = row.querySelector('.cr2-footer');
        if (sfooter && !sfooter.querySelector('.cr2-sense-next')) {
          sfooter.appendChild(button('Next Code Sense', 'cr2-footer-btn cr2-sense-next', function () { codeSenseNext(); }));
        }
      }
      if (opts.verifyNeedsCode) {
        if (row.querySelector('.cr2-needs-code')) return;
        var nbody = row.querySelector('.ai-body') || row;
        var ninfo = opts.verifyInfo || {};
        var nwrap = el('div', 'cr2-lang-ask cr2-needs-code');
        nwrap.appendChild(el('p', 'cr2-mini-label', 'Add the code you want checked'));
        nwrap.appendChild(el('p', 'cr2-chooser-note', 'Paste it in the message box below with your question. Or try a practice snippet instead.'));
        var nrow = el('div', 'cr2-lang-ask-row');
        nrow.appendChild(button('Paste code', 'cr2-lang-chip', function () {
          var inp = document.getElementById('input');
          if (navigator.clipboard && navigator.clipboard.readText) {
            navigator.clipboard.readText().then(function (txt) {
              if (!inp || !txt) return;
              inp.value = (inp.value ? inp.value + '\n' : '') + txt;
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              try { inp.focus(); } catch (e) {}
              toast('Code pasted - add what you want checked and send.');
            }).catch(function () { if (inp) { try { inp.focus(); } catch (e) {} } });
          } else if (inp) { try { inp.focus(); } catch (e) {} }
        }));
        nrow.appendChild(button('Try a practice snippet', 'cr2-lang-chip', function () {
          var lg = ninfo.language || '';
          if (lg) {
            ask('Give me a ' + lg + ' practice code ' + (ninfo.task === 'fix' ? 'fix.' : 'check.'));
          } else {
            openChooser({ level: ninfo.level || 'core' });
          }
        }));
        nwrap.appendChild(nrow);
        var nacts = nbody.querySelector('.reply-actions');
        if (nacts && nacts.parentNode === nbody) nbody.insertBefore(nwrap, nacts); else nbody.appendChild(nwrap);
        return;
      }
      if (opts.verifyFailed) {
        if (row.querySelector('.cr2-lang-retry')) return;
        var fbody = row.querySelector('.ai-body') || row;
        var fwrap = el('div', 'cr2-lang-ask cr2-lang-retry');
        fwrap.appendChild(el('p', 'cr2-mini-label', 'Live generation did not finish'));
        fwrap.appendChild(el('p', 'cr2-chooser-note', 'Try the same check again, or choose another language from the full LeetCode list.'));
        var fbtns = el('div', 'cr2-lang-ask-row');
        var retryText = opts.question || 'Give me a practice code check.';
        if (!hasPastedCode(retryText) && /^(check|fix)\s+(this\s+)?(?:[A-Za-z0-9+#.]+\s+)?code\.?$/i.test(String(retryText).trim())) {
          retryText = 'Give me a practice code check.';
        }
        fbtns.appendChild(button('Retry live check', 'cr2-lang-chip', function () { ask(retryText); }));
        fbtns.appendChild(button('Choose language', 'cr2-lang-chip', function () {
          openChooser({ pendingText: retryText, level: (opts.verifyInfo && opts.verifyInfo.level) || 'core' });
        }));
        fwrap.appendChild(fbtns);
        var facts = fbody.querySelector('.reply-actions');
        if (facts && facts.parentNode === fbody) fbody.insertBefore(fwrap, facts); else fbody.appendChild(fwrap);
        return;
      }
      if (!opts.verifyLanguageAsk) return;
      if (row.querySelector('.cr2-lang-ask')) return;
      var body = row.querySelector('.ai-body') || row;
      var wrap = el('div', 'cr2-lang-ask');
      wrap.appendChild(el('p', 'cr2-mini-label', 'Choose a code language:'));
      var rowBtns = el('div', 'cr2-lang-ask-row');
      wrap.appendChild(rowBtns);
      var infoLangs = opts.verifyInfo && Array.isArray(opts.verifyInfo.languages) ? opts.verifyInfo.languages : [];
      if (infoLangs.length) absorbLanguages(infoLangs);
      var choose = function (lg) {
        verifySet({ lang: lg, level: 'core', persist: true }).then(function () {
          wrap.textContent = '';
          wrap.appendChild(el('span', 'cr2-mini-label', 'Locked in. Loading your code check...'));
          var task = (opts.verifyInfo && opts.verifyInfo.task === 'fix') ? 'fix' : 'check';
          var q = String(opts.question || '');
          if (q && (hasPastedCode(q) || q.length > 80)) {
            ask(q);
          } else {
            ask('Give me a ' + (lg === 'mix' ? '' : lg + ' ') + 'practice code ' + (task === 'fix' ? 'fix.' : 'check.'));
          }
        });
      };
      var fill = function (list) {
        rowBtns.textContent = '';
        list.forEach(function (lg) {
          rowBtns.appendChild(button(lg, 'cr2-lang-chip', function () { choose(lg); }));
        });
        rowBtns.appendChild(button('Surprise me', 'cr2-lang-chip', function () { choose('mix'); }));
      };
      if (langCache.length) fill(langCache);
      else {
        rowBtns.appendChild(el('span', 'cr2-mini-label', 'Loading languages...'));
        loadLanguages().then(function (list) {
          if (list.length) fill(list);
          else rowBtns.textContent = 'Could not load languages.';
        });
      }
      var acts = body.querySelector('.reply-actions');
      if (acts && acts.parentNode === body) body.insertBefore(wrap, acts); else body.appendChild(wrap);
    } catch (e) {}
  }

  function boot() {
    try { loadLanguages(); } catch (e) {}
    try { if (ZL && typeof ZL.onReply === 'function') ZL.onReply(mountLanguageAsk); } catch (e) {}
    try { ensureComposerButton(); interceptSend(); } catch (e) {}
    try { setInterval(function () { ensureComposerButton(); interceptSend(); }, 1200); } catch (e) {}
    try {
      document.addEventListener('pointerdown', function (ev) {
        var panel = document.getElementById('zl-verify-chooser');
        if (!panel) return;
        var t = ev && ev.target;
        if (t && panel.contains(t)) return;
        if (t && t.closest && t.closest('#zl-verify-btn, #sendBtn, #input')) return;
        closeChooser();
      }, true);
    } catch (e) {}
    try { document.addEventListener('zivo-learning-state', function () { ensureComposerButton(); }); } catch (e) {}
  }

  VERIFY.buildCard = buildCard;
  VERIFY.openChooser = openChooser;
  VERIFY.startCodeSense = codeSenseStart;
  VERIFY.codeSenseNext = codeSenseNext;
  VERIFY.verifySet = verifySet;
  VERIFY.loadLanguages = loadLanguages;
  VERIFY.normalizeBlock = normalizeBlock;
  VERIFY.normalizeState = normalizeState;
  window.ZivoVerify = VERIFY;
  try { if (window.ZL && ZL.api) ZL.__setState = function (st) { try { if (window.ZivoLearning) { ZL.state = st; } } catch (e) {} }; } catch (e) {}
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
