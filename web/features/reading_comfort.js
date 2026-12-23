/* Zivo reading comfort + calm motion. Reads and stores preferences in
   localStorage('zivo-reading-prefs'), applies CSS variables on <html>, and adds
   a Reading comfort card to Settings. All CSS is flat and injected locally. */
(function () {
  'use strict';
  if (window.ZivoReading && window.ZivoReading.__zrcInstalled) return;

  var STORAGE_KEY = 'zivo-reading-prefs';
  var LEGACY_KEY = 'zivo-reading-size';
  var STYLE_ID = 'zrc-reading-style';
  var DEFAULTS = {
    size: 'md',
    line_height: 'normal',
    letter_spacing: 'normal',
    word_spacing: 'normal',
    measure: 'standard',
    font: 'ui',
    contrast: false,
    reduce_motion: 'system'
  };
  var CHOICES = {
    size: ['sm', 'md', 'lg', 'xl'],
    line_height: ['compact', 'normal', 'relaxed', 'loose'],
    letter_spacing: ['normal', 'wide', 'wider'],
    word_spacing: ['normal', 'wide'],
    measure: ['narrow', 'standard', 'wide'],
    font: ['ui', 'serif', 'legible'],
    reduce_motion: ['system', 'on', 'off']
  };
  var SERVER_KEYS = {
    size: 'reading_size',
    line_height: 'reading_line_height',
    letter_spacing: 'reading_letter_spacing',
    word_spacing: 'reading_word_spacing',
    measure: 'reading_measure',
    font: 'reading_font',
    contrast: 'reading_contrast',
    reduce_motion: 'reduce_motion'
  };
  var SIZE_CSS = {
    sm: { px: '15px', note: '0.9', legacy: 'sm', label: 'Small' },
    md: { px: '16.5px', note: '1', legacy: 'md', label: 'Medium' },
    lg: { px: '18.5px', note: '1.12', legacy: 'lg', label: 'Large' },
    xl: { px: '21px', note: '1.24', legacy: 'lg', label: 'Extra large' }
  };
  var LINE_CSS = {
    compact: { value: '1.42', scale: '0.89', label: 'Compact' },
    normal: { value: '1.6', scale: '1', label: 'Normal' },
    relaxed: { value: '1.78', scale: '1.1', label: 'Relaxed' },
    loose: { value: '1.95', scale: '1.2', label: 'Loose' }
  };
  var LETTER_CSS = { normal: '0em', wide: '0.02em', wider: '0.045em' };
  var WORD_CSS = { normal: 'normal', wide: '0.12em' };
  var MEASURE_CSS = { narrow: '48ch', standard: '64ch', wide: '80ch' };
  var FONT_CSS = {
    ui: 'var(--font-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif)',
    serif: 'var(--font-display,Georgia,"Iowan Old Style","Palatino Linotype","Times New Roman",serif)',
    legible: '"Atkinson Hyperlegible",Verdana,Tahoma,"Trebuchet MS",sans-serif'
  };
  var GROUPS = [
    { key: 'size', label: 'Text size', options: [['sm', 'Small'], ['md', 'Medium'], ['lg', 'Large'], ['xl', 'XL']] },
    { key: 'line_height', label: 'Line height', options: [['compact', 'Compact'], ['normal', 'Normal'], ['relaxed', 'Relaxed'], ['loose', 'Loose']] },
    { key: 'letter_spacing', label: 'Letter spacing', options: [['normal', 'Normal'], ['wide', 'Wide'], ['wider', 'Wider']] },
    { key: 'word_spacing', label: 'Word spacing', options: [['normal', 'Normal'], ['wide', 'Wide']] },
    { key: 'measure', label: 'Line width', options: [['narrow', 'Narrow'], ['standard', 'Standard'], ['wide', 'Wide']] },
    { key: 'font', label: 'Reading font', options: [['ui', 'Interface'], ['serif', 'Serif'], ['legible', 'Legible']] },
    { key: 'reduce_motion', label: 'Reduce motion', options: [['system', 'System'], ['on', 'On'], ['off', 'Off']] }
  ];

  var prefs = cloneDefaults();
  var saveTimer = 0;
  var settingsObserver = null;
  var orbMql = null;
  var lastCalm = null;
  var installed = false;

  function cloneDefaults() {
    return {
      size: DEFAULTS.size,
      line_height: DEFAULTS.line_height,
      letter_spacing: DEFAULTS.letter_spacing,
      word_spacing: DEFAULTS.word_spacing,
      measure: DEFAULTS.measure,
      font: DEFAULTS.font,
      contrast: DEFAULTS.contrast,
      reduce_motion: DEFAULTS.reduce_motion
    };
  }
  function clonePrefs(p) {
    p = p || prefs;
    return {
      size: p.size, line_height: p.line_height, letter_spacing: p.letter_spacing,
      word_spacing: p.word_spacing, measure: p.measure, font: p.font,
      contrast: !!p.contrast, reduce_motion: p.reduce_motion
    };
  }
  function has(obj, key) { return !!obj && Object.prototype.hasOwnProperty.call(obj, key); }

  function normalizeBoolean(raw) {
    if (typeof raw === 'boolean') return raw;
    if (typeof raw === 'number') return raw !== 0;
    if (typeof raw === 'string') {
      var s = raw.trim().toLowerCase();
      if (s === '1' || s === 'true' || s === 'on' || s === 'yes' || s === 'high') return true;
      if (s === '0' || s === 'false' || s === 'off' || s === 'no' || s === 'normal' || s === '') return false;
    }
    return null;
  }

  function normalizeValue(key, raw, fromServer) {
    try {
      if (key === 'contrast') {
        var b = normalizeBoolean(raw);
        return b === null ? null : b;
      }
      if (key === 'reduce_motion') {
        var rm = String(raw == null ? '' : raw).trim().toLowerCase();
        if (!rm) return fromServer ? null : 'system';
        if (rm === 'reduce' || rm === 'true' || rm === '1') rm = 'on';
        if (rm === 'false' || rm === '0' || rm === 'none') rm = 'off';
        if (CHOICES.reduce_motion.indexOf(rm) >= 0) return rm;
        return null;
      }
      if (key === 'font') {
        var f = String(raw == null ? '' : raw).trim().toLowerCase();
        if (f === 'default' || f === 'sans' || f === 'system' || f === 'interface') f = 'ui';
        if (f === 'dyslexic' || f === 'accessible' || f === 'legible-sans') f = 'legible';
        return CHOICES.font.indexOf(f) >= 0 ? f : null;
      }
      if (key === 'size') {
        var sz = String(raw == null ? '' : raw).trim().toLowerCase();
        if (sz === 'small') sz = 'sm';
        if (sz === 'medium' || sz === 'default') sz = 'md';
        if (sz === 'large') sz = 'lg';
        if (sz === 'xlarge' || sz === 'extra-large' || sz === 'extra_large') sz = 'xl';
        return CHOICES.size.indexOf(sz) >= 0 ? sz : null;
      }
      if (key === 'line_height') {
        var lh = String(raw == null ? '' : raw).trim().toLowerCase().replace(/\s*-\s*/g, '_');
        if (lh === 'default' || lh === 'medium') lh = 'normal';
        return CHOICES.line_height.indexOf(lh) >= 0 ? lh : null;
      }
      if (key === 'letter_spacing') {
        var ls = String(raw == null ? '' : raw).trim().toLowerCase();
        return CHOICES.letter_spacing.indexOf(ls) >= 0 ? ls : null;
      }
      if (key === 'word_spacing') {
        var ws = String(raw == null ? '' : raw).trim().toLowerCase();
        return CHOICES.word_spacing.indexOf(ws) >= 0 ? ws : null;
      }
      if (key === 'measure') {
        var ms = String(raw == null ? '' : raw).trim().toLowerCase();
        if (ms === 'default') ms = 'standard';
        return CHOICES.measure.indexOf(ms) >= 0 ? ms : null;
      }
    } catch (e) {}
    return null;
  }

  function readLegacySize() {
    try {
      var v = String(localStorage.getItem(LEGACY_KEY) || '').trim().toLowerCase();
      return normalizeValue('size', v);
    } catch (e) {}
    return null;
  }

  function writeStored(p) {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(clonePrefs(p || prefs)));
    } catch (e) {}
  }

  function readStored() {
    var out = cloneDefaults();
    var obj = null, hadStored = false, changed = false;
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        var parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') { obj = parsed; hadStored = true; }
      }
    } catch (e) {}
    if (obj) {
      Object.keys(DEFAULTS).forEach(function (key) {
        if (!has(obj, key)) return;
        var val = normalizeValue(key, obj[key], false);
        if (val !== null) out[key] = val;
      });
    }
    var legacy = readLegacySize();
    var missingSize = !obj || !has(obj, 'size') || normalizeValue('size', obj.size) === null;
    if (legacy && missingSize) {
      out.size = legacy;
      changed = true;
    }
    if (changed && !hadStored) writeStored(out);
    else if (changed) writeStored(out);
    return out;
  }

  function prefsFromServerProfile(profile) {
    if (!profile || typeof profile !== 'object') return null;
    var raw = (profile.prefs && typeof profile.prefs === 'object') ? profile.prefs : null;
    if (!raw) return null;
    var out = null;
    Object.keys(SERVER_KEYS).forEach(function (key) {
      var sk = SERVER_KEYS[key];
      if (!has(raw, sk)) return;
      var val = normalizeValue(key, raw[sk], true);
      if (val === null) return;
      if (!out) out = {};
      out[key] = val;
    });
    return out;
  }

  function mergeServerProfile(profile) {
    var sp = prefsFromServerProfile(profile);
    if (!sp) return false;
    var changed = false;
    Object.keys(sp).forEach(function (key) {
      if (prefs[key] !== sp[key]) { prefs[key] = sp[key]; changed = true; }
    });
    if (!changed) return false;
    writeStored(prefs);
    applyPrefs();
    syncSettingsCard();
    return true;
  }

  function osReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (e) { return false; }
  }

  function motionReduced() {
    try {
      if (document.documentElement.getAttribute('data-calm') === '1') return true;
    } catch (e) {}
    if (!prefs || prefs.reduce_motion === 'off') return false;
    if (prefs.reduce_motion === 'on') return true;
    return osReducedMotion();
  }

  function updateOrbMotion() {
    if (!orbMql) {
      try {
        if (typeof orbReduceMotion !== 'undefined' && orbReduceMotion) orbMql = orbReduceMotion;
      } catch (e) {}
    }
    if (!orbMql || orbMql.__zrcPatched) return;
    try {
      Object.defineProperty(orbMql, 'matches', {
        configurable: true,
        enumerable: false,
        get: function () { return motionReduced(); }
      });
      orbMql.__zrcPatched = true;
    } catch (e) {}
  }

  function syncLegacySize(p) {
    var size = p && SIZE_CSS[p.size] ? p.size : 'md';
    var legacy = SIZE_CSS[size].legacy;
    try { if (typeof readingSize !== 'undefined') readingSize = legacy; } catch (e) {}
    try { document.documentElement.dataset.reading = legacy; } catch (e) {}
    try { localStorage.setItem(LEGACY_KEY, legacy); } catch (e) {}
  }

  function applyPrefs() {
    try {
      var root = document.documentElement;
      var size = SIZE_CSS[prefs.size] || SIZE_CSS.md;
      var line = LINE_CSS[prefs.line_height] || LINE_CSS.normal;
      var letter = LETTER_CSS[prefs.letter_spacing] || LETTER_CSS.normal;
      var word = WORD_CSS[prefs.word_spacing] || WORD_CSS.normal;
      var measure = MEASURE_CSS[prefs.measure] || MEASURE_CSS.standard;
      var font = FONT_CSS[prefs.font] || FONT_CSS.ui;
      var style = root.style;
      style.setProperty('--zr-size', size.px);
      style.setProperty('--zr-line', line.value);
      style.setProperty('--zr-line-scale', line.scale);
      style.setProperty('--zr-letter', letter);
      style.setProperty('--zr-word', word);
      style.setProperty('--zr-measure', measure);
      style.setProperty('--zr-font', font);
      style.setProperty('--zr-note-scale', size.note);
      if (prefs.contrast) root.setAttribute('data-zr-contrast', 'high');
      else root.removeAttribute('data-zr-contrast');
      var calm = prefs.reduce_motion === 'on';
      if (calm) root.setAttribute('data-calm', '1');
      else root.removeAttribute('data-calm');
      syncLegacySize(prefs);
      if (lastCalm !== calm) {
        var changedCalm = lastCalm !== null;
        lastCalm = calm;
        updateOrbMotion();
        if (changedCalm) {
          try {
            var detail = { calm: calm, reduced: motionReduced(), source: 'ZivoReading' };
            document.dispatchEvent(new CustomEvent('zivo-calm-change', { detail: detail }));
            window.dispatchEvent(new CustomEvent('zivo-calm-change', { detail: detail }));
          } catch (e) {}
        }
      }
    } catch (e) {}
  }

  function toServerPatch(p) {
    p = p || prefs;
    return {
      reading_size: p.size,
      reading_line_height: p.line_height,
      reading_letter_spacing: p.letter_spacing,
      reading_word_spacing: p.word_spacing,
      reading_measure: p.measure,
      reading_font: p.font,
      reading_contrast: !!p.contrast,
      reduce_motion: p.reduce_motion
    };
  }

  function persistServerNow() {
    var patch = toServerPatch(prefs);
    try {
      return fetch('/api/profile', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({ prefs: patch })
      }).then(function (r) {
        if (!r || !r.ok) return false;
        return r.json().catch(function () { return {}; }).then(function (d) {
          return !!(d && d.ok);
        });
      }).catch(function () { return false; });
    } catch (e) {}
    return Promise.resolve(false);
  }

  function runServerSave() {
    if (saveTimer) { try { clearTimeout(saveTimer); } catch (e) {} saveTimer = 0; }
    persistServerNow().then(function (ok) {
      var st = document.getElementById('zrcStatus');
      if (st) st.textContent = ok ? 'Synced to your profile.' : 'Saved on this device.';
    });
  }

  function scheduleServerSave(immediate) {
    if (saveTimer) { try { clearTimeout(saveTimer); } catch (e) {} saveTimer = 0; }
    if (immediate) { runServerSave(); return; }
    saveTimer = setTimeout(runServerSave, 320);
  }

  function setPref(key, raw, opts) {
    opts = opts || {};
    if (!has(DEFAULTS, key)) return false;
    var val = normalizeValue(key, raw, false);
    if (val === null) return false;
    var prev = prefs[key];
    prefs[key] = val;
    writeStored(prefs);
    applyPrefs();
    syncSettingsCard();
    if (prev !== val) {
      var st = document.getElementById('zrcStatus');
      if (st) st.textContent = 'Preview applied.';
      if (opts.persist !== false) scheduleServerSave(!!opts.immediate);
      if (opts.announce) {
        try {
          if (typeof window.toast === 'function') {
            if (key === 'size') window.toast('Reading size: ' + SIZE_CSS[val].label);
          }
        } catch (e) {}
      }
    }
    return true;
  }

  function resetPrefs() {
    prefs = cloneDefaults();
    writeStored(prefs);
    applyPrefs();
    syncSettingsCard();
    var st = document.getElementById('zrcStatus');
    if (st) st.textContent = 'Reading comfort reset to defaults.';
    scheduleServerSave(true);
  }

  function buildReadCss() {
    return [
      'html{--zr-size:16.5px;--zr-line:1.6;--zr-line-scale:1;--zr-letter:0em;--zr-word:normal;--zr-measure:64ch;--zr-note-scale:1;}',
      '.ai-text{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;font-size:var(--zr-size,16.5px)!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;max-width:var(--zr-measure,64ch);}',
      '.ai-text p,.ai-text li,.ai-text blockquote{line-height:inherit!important;letter-spacing:inherit!important;word-spacing:inherit!important;}',
      '.msg .bubble,.msg.user .bubble,.msg.user:not(.live-msg) .bubble,.msg.user .live-bubble{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;font-size:calc(var(--zr-size,16.5px) * .97)!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;}',
      '.msg.user .bubble,.msg.user .live-bubble{max-width:min(88%,var(--zr-measure,64ch))!important;}',
      '.lb-card,.quiz,.cr-card,.review-card{font-family:var(--zr-font,var(--font-ui,sans-serif));}',
      '.lb-title,.quiz-question,.review-question,.review-fc-text,.lb-fc-text,.lb-step-title,.lb-term-row dt{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;}',
      '.lb-title{font-size:calc(var(--zr-size,16.5px) * 1.03)!important;}',
      '.quiz-question,.review-question{font-size:calc(var(--zr-size,16.5px) * 1.12)!important;}',
      '.lb-fc-text{font-size:var(--zr-size,16.5px)!important;}',
      '.review-fc-text{font-size:calc(var(--zr-size,16.5px) * 1.2)!important;}',
      '.lb-detail,.lb-term-row dd,.lb-table,.lb-example,.lb-tip,.quiz-option,.quiz-feedback,.review-option,.review-feedback,.cr-prompt,.cr-hint,.cr-result,.cr-sol-text,.pr-explanation,.wc-text,.wc-why,.wc-clean-note,.wc-tips li,.review-recent-prompt,.rv-due-prompt,.lib-preview,.src-preview,.pp-memory-text{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;font-size:calc(var(--zr-size,16.5px) * .88)!important;}',
      '.lb-step-title,.lb-tl-title,.lb-term-row dt,.pr-prompt,.pr-item-text,.wc-overall-text,.lib-title,.sp-turn-preview{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;font-size:calc(var(--zr-size,16.5px) * .97)!important;}',
      '.lb-table thead th,.lb-table tbody th,.lb-table td{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;font-size:calc(var(--zr-size,16.5px) * .82)!important;}',
      '.review-option-text,.quiz-option-text{font-size:inherit!important;line-height:inherit!important;letter-spacing:inherit!important;word-spacing:inherit!important;}',
      '.doc-preview-text,.doc-editor{font-size:calc(var(--zr-size,16.5px) * .82)!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;}',
      '.pr-explanation,.wc-tips li{max-width:var(--zr-measure,64ch);}',
      '.lb-fc-text{font-family:var(--zr-font,var(--font-ui,sans-serif))!important;line-height:var(--zr-line,1.6)!important;letter-spacing:var(--zr-letter,0em)!important;word-spacing:var(--zr-word,normal)!important;}',
      '.wc-card,.wc-original,.wc-rewrite,.review-card,.lb-card,.quiz,.cr-card{line-height:var(--zr-line,1.6);}',
      '.ns-paper .ns-title{font-size:calc(var(--ns-title,42px) * var(--zr-note-scale,1))!important;}',
      '.ns-paper .ns-heading{font-size:calc(var(--ns-heading,25px) * var(--zr-note-scale,1))!important;line-height:calc(1.3 * var(--zr-line-scale,1))!important;letter-spacing:calc(var(--ns-letter,0em) + var(--zr-letter,0em))!important;word-spacing:var(--zr-word,normal)!important;}',
      '.ns-paper .ns-subtitle,.ns-paper .ns-point-text,.ns-paper .ns-bullet{font-size:calc(var(--ns-body,18px) * var(--zr-note-scale,1))!important;line-height:calc(var(--ns-line,1.55) * var(--zr-line-scale,1))!important;letter-spacing:calc(var(--ns-letter,0em) + var(--zr-letter,0em))!important;word-spacing:var(--zr-word,normal)!important;}',
      '@media(max-width:390px){',
      '.ns-paper .ns-title{font-size:calc(var(--ns-title,42px) * .82 * var(--zr-note-scale,1))!important;}',
      '.ns-paper .ns-heading{font-size:calc(var(--ns-heading,25px) * .9 * var(--zr-note-scale,1))!important;}',
      '.ns-paper .ns-subtitle,.ns-paper .ns-point-text,.ns-paper .ns-bullet{font-size:calc(var(--ns-body,18px) * .94 * var(--zr-note-scale,1))!important;}',
      '}'
    ].join('\n');
  }

  function buildContrastCss() {
    return [
      'html[data-zr-contrast="high"]{--bg:#ffffff;--ink:#000000;--muted:#222222;--line:#000000;--line-strong:#000000;--soft:#f0f0f0;--surface:#ffffff;--surface-2:#ffffff;--surface-3:#f0f0f0;--blue:#003c9d;--blue-soft:#ffffff;--blue-line:#003c9d;--blue-ink:#003c9d;--focus:#000000;}',
      'html[data-zr-contrast="high"][data-theme="dark"]{--bg:#000000;--ink:#ffffff;--muted:#e6e6e6;--line:#ffffff;--line-strong:#ffffff;--soft:#111111;--surface:#000000;--surface-2:#000000;--surface-3:#111111;--blue:#9ecbff;--blue-soft:#001b3d;--blue-line:#9ecbff;--blue-ink:#9ecbff;--focus:#ffffff;}',
      'html[data-zr-contrast="high"] body{background:var(--bg)!important;color:var(--ink)!important;}',
      'html[data-zr-contrast="high"] *,html[data-zr-contrast="high"] *::before,html[data-zr-contrast="high"] *::after{background-image:none!important;box-shadow:none!important;text-shadow:none!important;}',
      'html[data-zr-contrast="high"] .topbar,html[data-zr-contrast="high"] .composer,html[data-zr-contrast="high"] .composer-wrap,html[data-zr-contrast="high"] .theme-menu,html[data-zr-contrast="high"] .reason-menu,html[data-zr-contrast="high"] .toast,html[data-zr-contrast="high"] .pg-card,html[data-zr-contrast="high"] .quiz,html[data-zr-contrast="high"] .lb-card,html[data-zr-contrast="high"] .diagram-card,html[data-zr-contrast="high"] .cr-card,html[data-zr-contrast="high"] .review-card,html[data-zr-contrast="high"] .user-edit-card,html[data-zr-contrast="high"] .source-chip,html[data-zr-contrast="high"] .doc-preview-text,html[data-zr-contrast="high"] .doc-editor,html[data-zr-contrast="high"] .quiz-option,html[data-zr-contrast="high"] .review-option,html[data-zr-contrast="high"] .lb-fc-card,html[data-zr-contrast="high"] .lb-table-wrap,html[data-zr-contrast="high"] .lb-term-row,html[data-zr-contrast="high"] .ns-paper{background-image:none!important;box-shadow:none!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important;}',
      'html[data-zr-contrast="high"] .ai-text,html[data-zr-contrast="high"] .quiz-question,html[data-zr-contrast="high"] .quiz-option,html[data-zr-contrast="high"] .quiz-feedback,html[data-zr-contrast="high"] .review-question,html[data-zr-contrast="high"] .review-fc-text,html[data-zr-contrast="high"] .review-option,html[data-zr-contrast="high"] .review-feedback,html[data-zr-contrast="high"] .lb-title,html[data-zr-contrast="high"] .lb-detail,html[data-zr-contrast="high"] .lb-fc-text,html[data-zr-contrast="high"] .lb-step-title,html[data-zr-contrast="high"] .lb-tl-title,html[data-zr-contrast="high"] .lb-term-row dt,html[data-zr-contrast="high"] .lb-term-row dd,html[data-zr-contrast="high"] .lb-table,html[data-zr-contrast="high"] .lb-example,html[data-zr-contrast="high"] .lb-tip,html[data-zr-contrast="high"] .cr-prompt,html[data-zr-contrast="high"] .cr-sol-text,html[data-zr-contrast="high"] .cr-result,html[data-zr-contrast="high"] .cr-hint,html[data-zr-contrast="high"] .pr-prompt,html[data-zr-contrast="high"] .pr-item-text,html[data-zr-contrast="high"] .pr-explanation,html[data-zr-contrast="high"] .wc-text,html[data-zr-contrast="high"] .wc-why,html[data-zr-contrast="high"] .wc-overall-text,html[data-zr-contrast="high"] .wc-clean-note,html[data-zr-contrast="high"] .wc-tips li,html[data-zr-contrast="high"] .lib-title,html[data-zr-contrast="high"] .lib-preview,html[data-zr-contrast="high"] .src-preview,html[data-zr-contrast="high"] .doc-preview-text,html[data-zr-contrast="high"] .doc-editor,html[data-zr-contrast="high"] .pp-memory-text,html[data-zr-contrast="high"] .rv-due-prompt,html[data-zr-contrast="high"] .review-recent-prompt,html[data-zr-contrast="high"] .ns-paper .ns-title,html[data-zr-contrast="high"] .ns-paper .ns-heading,html[data-zr-contrast="high"] .ns-paper .ns-point-text,html[data-zr-contrast="high"] .ns-paper .ns-subtitle{color:var(--ink)!important;}',
      'html[data-zr-contrast="high"] .msg.user .bubble,html[data-zr-contrast="high"] .msg.user .live-bubble{background:var(--ink)!important;background-image:none!important;color:var(--bg)!important;border:1px solid var(--line-strong)!important;}',
      'html[data-zr-contrast="high"] .msg.user .bubble *,html[data-zr-contrast="high"] .msg.user .live-bubble *{color:inherit!important;}',
      'html[data-zr-contrast="high"] .quiz-option,html[data-zr-contrast="high"] .review-option{background:var(--surface)!important;border-color:var(--line-strong)!important;color:var(--ink)!important;}',
      'html[data-zr-contrast="high"] .quiz-option.correct,html[data-zr-contrast="high"] .review-option.is-correct{border-color:var(--blue)!important;border-width:2px!important;}',
      'html[data-zr-contrast="high"] .quiz-option.incorrect,html[data-zr-contrast="high"] .review-option.is-wrong{border-color:var(--ink)!important;border-width:2px!important;}',
      'html[data-zr-contrast="high"] .ns-paper{background-color:var(--surface)!important;color:var(--ink)!important;border:1px solid var(--line-strong)!important;}',
      'html[data-zr-contrast="high"] .lb-fc-card,html[data-zr-contrast="high"] .review-fc-card,html[data-zr-contrast="high"] .quiz-feedback,html[data-zr-contrast="high"] .review-feedback{background:var(--surface)!important;color:var(--ink)!important;border:1px solid var(--line-strong)!important;}',
      'html[data-zr-contrast="high"] .lb-svg-wrap,html[data-zr-contrast="high"] .diagram-card{background:var(--surface)!important;}',
      'html[data-zr-contrast="high"] .lb-alt,html[data-zr-contrast="high"] .lb-alt-list{background:var(--surface)!important;color:var(--ink)!important;border-color:var(--line)!important;}'
    ].join('\n');
  }

  function buildCalmCss() {
    return [
      'html[data-calm="1"]{scroll-behavior:auto!important;}',
      'html[data-calm="1"] *,html[data-calm="1"] *::before,html[data-calm="1"] *::after{animation:none!important;transition:none!important;scroll-behavior:auto!important;}',
      'html[data-calm="1"]::view-transition-group(*),html[data-calm="1"]::view-transition-old(*),html[data-calm="1"]::view-transition-new(*){animation:none!important;}',
      'html[data-calm="1"] .ai-text .reveal-word{opacity:1!important;filter:none!important;transform:none!important;transition:none!important;}',
      'html[data-calm="1"] .work-trace{scroll-behavior:auto!important;}',
      'html[data-calm="1"] .welcome .hero-orb-wrap::before,html[data-calm="1"] .voice-dock-orb::before,html[data-calm="1"] .voice-dock-orb::after{transform:none!important;animation:none!important;}',
      'html[data-calm="1"] .live-bubble::before{display:none!important;}',
      '@media(prefers-reduced-motion:reduce){.ai-text .reveal-word{opacity:1!important;filter:none!important;transform:none!important;}.work-trace{scroll-behavior:auto!important;}}'
    ].join('\n');
  }

  function buildSettingsCss() {
    return [
      '.zrc-card{background:var(--surface)!important;border:1px solid var(--line)!important;border-radius:22px!important;box-shadow:none!important;padding:20px!important;background-image:none!important;}',
      '.zrc-card .pg-card-title{font-size:16px!important;font-weight:750!important;color:var(--ink)!important;margin:0 0 4px!important;}',
      '.zrc-card .pg-card-sub{color:var(--muted)!important;font-size:12px!important;line-height:1.5!important;margin:0 0 14px!important;}',
      '.zrc-groups{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 16px;}',
      '.zrc-group{min-width:0;border:1px solid var(--line);border-radius:14px;background:var(--surface-2);padding:10px 11px;box-shadow:none!important;}',
      '.zrc-group-label{display:block;font-size:11.5px;font-weight:700;line-height:1.3;color:var(--ink);margin:0 0 7px;}',
      '.zrc-options{display:flex;flex-wrap:wrap;gap:6px;}',
      '.zrc-opt{appearance:none;-webkit-appearance:none;display:inline-flex;align-items:center;justify-content:center;min-height:30px;padding:0 10px;border:1px solid var(--line-strong);border-radius:999px;background:var(--surface);color:var(--ink);font:inherit;font-size:11.5px;font-weight:650;line-height:1.15;cursor:pointer;box-shadow:none!important;transition:none;}',
      '.zrc-opt:hover{background:var(--soft);border-color:var(--line-strong);}',
      '.zrc-opt[aria-checked="true"]{background:var(--ink);border-color:var(--ink);color:var(--bg);box-shadow:none!important;}',
      '.zrc-opt:focus-visible,.zrc-switch:focus-visible,.zrc-btn:focus-visible{outline:2px solid var(--focus,var(--ink,#0d0d0d));outline-offset:2px;}',
      '.zrc-extras{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:12px;}',
      '.zrc-switch{display:inline-flex;align-items:center;gap:8px;min-height:34px;padding:0 12px;border:1px solid var(--line-strong);border-radius:999px;background:var(--surface);color:var(--ink);font:inherit;font-size:11.5px;font-weight:650;cursor:pointer;box-shadow:none!important;transition:none;}',
      '.zrc-switch:hover{background:var(--soft);border-color:var(--line-strong);}',
      '.zrc-switch[aria-checked="true"]{background:var(--soft);border-color:var(--line-strong);}',
      '.zrc-switch-state{display:inline-flex;align-items:center;min-height:20px;padding:0 7px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--muted);font-size:10px;font-weight:750;line-height:1;}',
      '.zrc-switch[aria-checked="true"] .zrc-switch-state{background:var(--ink);border-color:var(--ink);color:var(--bg);}',
      '.zrc-foot{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:12px;padding-top:11px;border-top:1px solid var(--line);}',
      '.zrc-btn{display:inline-flex;align-items:center;justify-content:center;min-height:32px;padding:0 12px;border:1px solid var(--line-strong);border-radius:999px;background:var(--surface);color:var(--ink);font:inherit;font-size:11.5px;font-weight:650;line-height:1.2;cursor:pointer;box-shadow:none!important;transition:none;}',
      '.zrc-btn:hover{background:var(--soft);border-color:var(--line-strong);}',
      '.zrc-status{font-size:11.5px;line-height:1.4;color:var(--muted);}',
      'html[data-theme="dark"] .zrc-group{background:var(--surface-2)!important;border-color:var(--line)!important;}',
      'html[data-theme="dark"] .zrc-opt,html[data-theme="dark"] .zrc-switch,html[data-theme="dark"] .zrc-btn{background:var(--surface)!important;border-color:var(--line-strong)!important;color:var(--ink)!important;}',
      'html[data-theme="dark"] .zrc-opt:hover,html[data-theme="dark"] .zrc-switch:hover,html[data-theme="dark"] .zrc-btn:hover{background:var(--soft)!important;border-color:var(--line-strong)!important;}',
      'html[data-theme="dark"] .zrc-opt[aria-checked="true"]{background:var(--ink)!important;border-color:var(--ink)!important;color:#171717!important;}',
      'html[data-theme="dark"] .zrc-switch[aria-checked="true"]{background:var(--soft)!important;border-color:var(--line-strong)!important;color:var(--ink)!important;}',
      'html[data-theme="dark"] .zrc-switch[aria-checked="true"] .zrc-switch-state{background:var(--ink)!important;border-color:var(--ink)!important;color:#171717!important;}',
      '@media(max-width:640px){.zrc-groups{grid-template-columns:minmax(0,1fr);}.zrc-card{padding:16px!important;}}'
    ].join('\n');
  }

  function ensureStyle() {
    try {
      if (document.getElementById(STYLE_ID)) return;
      var style = document.createElement('style');
      style.id = STYLE_ID;
      style.textContent = [
        buildReadCss(),
        buildContrastCss(),
        buildCalmCss(),
        buildSettingsCss()
      ].join('\n');
      (document.head || document.documentElement).appendChild(style);
    } catch (e) {}
  }

  function makeEl(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function onOptionKeydown(e, key, buttons, index) {
    var dir = 0;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') dir = 1;
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') dir = -1;
    else if (e.key === 'Home') dir = 0;
    else if (e.key === 'End') dir = 0;
    else return;
    e.preventDefault();
    var next = index;
    if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = buttons.length - 1;
    else next = (index + dir + buttons.length) % buttons.length;
    var target = buttons[next];
    if (!target) return;
    setPref(key, target.dataset.zrcValue, { persist: true });
    try { target.focus({ preventScroll: true }); } catch (err) { try { target.focus(); } catch (e2) {} }
  }

  function buildGroup(group) {
    var wrap = makeEl('div', 'zrc-group');
    var labelId = 'zrcLbl-' + group.key;
    var label = makeEl('span', 'zrc-group-label', group.label);
    label.id = labelId;
    wrap.appendChild(label);
    wrap.setAttribute('role', 'radiogroup');
    wrap.setAttribute('aria-labelledby', labelId);
    var row = makeEl('div', 'zrc-options');
    var buttons = [];
    group.options.forEach(function (pair) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'zrc-opt';
      btn.dataset.zrcKey = group.key;
      btn.dataset.zrcValue = pair[0];
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', 'false');
      btn.tabIndex = -1;
      btn.textContent = pair[1];
      btn.addEventListener('click', function () {
        if (prefs[group.key] !== pair[0]) setPref(group.key, pair[0], { persist: true });
        else syncSettingsCard();
      });
      btn.addEventListener('keydown', function (e) {
        var idx = buttons.indexOf(btn);
        onOptionKeydown(e, group.key, buttons, idx);
      });
      buttons.push(btn);
      row.appendChild(btn);
    });
    wrap.appendChild(row);
    return wrap;
  }

  function buildSettingsCard() {
    var card = makeEl('section', 'pg-card set-card-full zrc-card');
    card.id = 'zrcReadingCard';
    card.dataset.zrcMounted = '1';
    card.setAttribute('aria-labelledby', 'zrcReadingTitle');
    var title = makeEl('h2', 'pg-card-title', 'Reading comfort');
    title.id = 'zrcReadingTitle';
    card.appendChild(title);
    card.appendChild(makeEl('p', 'pg-card-sub', 'Text size, spacing, contrast and calm motion. Changes preview right away and save to this device and your profile.'));
    var groupsWrap = makeEl('div', 'zrc-groups');
    GROUPS.forEach(function (group) { groupsWrap.appendChild(buildGroup(group)); });
    card.appendChild(groupsWrap);

    var extras = makeEl('div', 'zrc-extras');
    var toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.id = 'zrcContrastToggle';
    toggle.className = 'zrc-switch';
    toggle.setAttribute('role', 'switch');
    toggle.setAttribute('aria-checked', 'false');
    toggle.appendChild(makeEl('span', '', 'High contrast'));
    var swState = makeEl('span', 'zrc-switch-state', 'Off');
    swState.id = 'zrcContrastState';
    toggle.appendChild(swState);
    toggle.addEventListener('click', function () {
      setPref('contrast', !prefs.contrast, { persist: true });
    });
    extras.appendChild(toggle);
    card.appendChild(extras);

    var foot = makeEl('div', 'zrc-foot');
    var reset = makeEl('button', 'zrc-btn', 'Reset defaults');
    reset.type = 'button';
    reset.id = 'zrcResetBtn';
    reset.addEventListener('click', resetPrefs);
    foot.appendChild(reset);
    var status = makeEl('span', 'zrc-status', '');
    status.id = 'zrcStatus';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    foot.appendChild(status);
    card.appendChild(foot);
    return card;
  }

  function syncSettingsCard() {
    var card = document.getElementById('zrcReadingCard');
    if (!card) return;
    GROUPS.forEach(function (group) {
      var buttons = card.querySelectorAll('button[data-zrc-key="' + group.key + '"]');
      var current = group.key === 'contrast' ? null : prefs[group.key];
      var hasSelected = false;
      buttons.forEach(function (btn) {
        var on = btn.dataset.zrcValue === current;
        if (on) hasSelected = true;
        var nextChecked = on ? 'true' : 'false';
        if (btn.getAttribute('aria-checked') !== nextChecked) btn.setAttribute('aria-checked', nextChecked);
        if (btn.tabIndex !== (on ? 0 : -1)) btn.tabIndex = on ? 0 : -1;
      });
      if (!hasSelected && buttons.length) {
        buttons[0].tabIndex = 0;
        if (buttons[0].getAttribute('aria-checked') !== 'true') buttons[0].setAttribute('aria-checked', 'true');
      }
    });
    var toggle = document.getElementById('zrcContrastToggle');
    if (toggle) {
      var checked = prefs.contrast ? 'true' : 'false';
      if (toggle.getAttribute('aria-checked') !== checked) toggle.setAttribute('aria-checked', checked);
      var state = document.getElementById('zrcContrastState');
      var nextText = prefs.contrast ? 'On' : 'Off';
      if (state && state.textContent !== nextText) state.textContent = nextText;
    }
  }

  function injectSettingsCard() {
    try {
      var host = document.getElementById('pageSettings');
      if (!host) return;
      if (host.querySelector('#zrcReadingCard')) { syncSettingsCard(); return; }
      var grid = host.querySelector('.set-grid');
      if (!grid) return;
      var card = buildSettingsCard();
      var lang = document.getElementById('languageCard');
      if (lang && lang.parentNode === grid) grid.insertBefore(card, lang.nextSibling);
      else grid.appendChild(card);
      syncSettingsCard();
      try { if (typeof window.syncSettingsPage === 'function' && document.body && document.body.dataset.page === 'settings') window.syncSettingsPage(); } catch (e) {}
    } catch (e) {}
  }

  function startSettingsObserver() {
    try {
      if (settingsObserver) return;
      var host = document.getElementById('pageSettings');
      if (!host || typeof MutationObserver === 'undefined') return;
      settingsObserver = new MutationObserver(function (mutations) {
        var card = document.getElementById('zrcReadingCard');
        if (card && mutations && mutations.length) {
          var onlyCard = true;
          for (var i = 0; i < mutations.length; i++) {
            var target = mutations[i].target;
            var el = target && target.nodeType === 1 ? target : (target && target.parentElement);
            if (!el || !card.contains(el)) { onlyCard = false; break; }
          }
          if (onlyCard) return;
        }
        injectSettingsCard();
      });
      settingsObserver.observe(host, { childList: true, subtree: true });
    } catch (e) {}
  }

  function wrapGlobalFn(name, after) {
    try {
      var orig = window[name];
      if (typeof orig !== 'function' || orig.__zrcWrapped) return;
      var wrapped = function () {
        var res = orig.apply(this, arguments);
        try { after.apply(this, arguments); } catch (e) {}
        return res;
      };
      wrapped.__zrcWrapped = true;
      window[name] = wrapped;
    } catch (e) {}
  }

  function installGlobals() {
    wrapGlobalFn('renderSettingsPage', function () { injectSettingsCard(); });
    wrapGlobalFn('applyProfileSnapshot', function (res, d) {
      if (d && d.profile) mergeServerProfile(d.profile);
    });
    try {
      var origSmooth = window.startSmoothTransition;
      if (typeof origSmooth === 'function' && !origSmooth.__zrcMotionWrapped) {
        var smoothWrap = function (update, kind) {
          if (motionReduced()) { if (typeof update === 'function') update(); return null; }
          return origSmooth.call(this, update, kind);
        };
        smoothWrap.__zrcMotionWrapped = true;
        smoothWrap.__zrcWrapped = true;
        window.startSmoothTransition = smoothWrap;
      }
    } catch (e) {}
    try {
      if (typeof window.setReadingSize === 'function' && !window.setReadingSize.__zrcWrapped) {
        var sizeWrap = function (v) {
          var norm = normalizeValue('size', v);
          if (!norm) norm = 'md';
          var ok = setPref('size', norm, { persist: true, announce: true });
          if (ok) {
            try { if (typeof window.syncSettingsPage === 'function') window.syncSettingsPage(); } catch (e) {}
          }
          return ok;
        };
        sizeWrap.__zrcWrapped = true;
        window.setReadingSize = sizeWrap;
      }
    } catch (e) {}
  }

  function fetchInitialProfile() {
    try {
      fetch('/api/profile', { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } })
        .then(function (r) { return (r && r.ok) ? r.json().catch(function () { return null; }) : null; })
        .then(function (d) { if (d && d.profile) mergeServerProfile(d.profile); })
        .catch(function () {});
    } catch (e) {}
  }

  function init() {
    if (installed) return;
    installed = true;
    try { orbMql = (typeof orbReduceMotion !== 'undefined' && orbReduceMotion) ? orbReduceMotion : null; } catch (e) {}
    try { if (!orbMql && window.orbReduceMotion) orbMql = window.orbReduceMotion; } catch (e) {}
    prefs = readStored();
    writeStored(prefs);
    ensureStyle();
    installGlobals();
    applyPrefs();
    injectSettingsCard();
    startSettingsObserver();
    fetchInitialProfile();
  }

  window.ZivoReading = {
    __zrcInstalled: true,
    storageKey: STORAGE_KEY,
    legacyKey: LEGACY_KEY,
    defaults: function () { return cloneDefaults(); },
    prefs: function () { return clonePrefs(); },
    getPrefs: function () { return clonePrefs(); },
    setPref: setPref,
    set: setPref,
    reset: resetPrefs,
    apply: applyPrefs,
    motionReduced: motionReduced,
    serverPatch: function () { return toServerPatch(prefs); }
  };

  if (document.readyState === 'loading') {
    try { document.addEventListener('DOMContentLoaded', init, { once: true }); } catch (e) {}
  } else {
    init();
  }
})();
