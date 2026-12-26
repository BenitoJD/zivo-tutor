/* Zivo voice and spoken study pipeline: sentence TTS, Listen transcript, reading
   lab helpers, spoken review, language drills, recap follow-up and audio lessons.
   Flat solid surfaces and 1px rules only. Defensive: every section fails soft. */
(function () {
  'use strict';
  if (window.__zivoVoicePipelineLoaded) return;
  window.__zivoVoicePipelineLoaded = true;

  function byId(id) { return document.getElementById(id); }
  function mk(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function mkBtn(label, cls, onClick, opts) {
    opts = opts || {};
    var b = document.createElement('button');
    b.type = 'button';
    b.className = cls || 'pg-btn is-sm';
    b.textContent = String(label == null ? '' : label);
    if (opts.id) b.id = opts.id;
    if (opts.ariaLabel) b.setAttribute('aria-label', opts.ariaLabel);
    if (opts.title) b.title = opts.title;
    if (opts.data) {
      Object.keys(opts.data).forEach(function (k) { b.dataset[k] = String(opts.data[k]); });
    }
    if (opts.disabled) b.disabled = true;
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function setText(node, text) {
    if (!node) return;
    var s = String(text == null ? '' : text);
    if (node.textContent !== s) node.textContent = s;
  }
  function toastMsg(msg) {
    try { if (typeof toast === 'function') { toast(msg); return; } } catch (e) {}
  }
  function hasDashes(s) { return /[\u2012\u2013\u2014\u2015]/.test(String(s || '')); }
  function cleanDashText(s) { return String(s == null ? '' : s).replace(/[\u2012\u2013\u2014\u2015]/g, ' ').replace(/\s+/g, ' ').trim(); }

  function apiJsonSafe(url, opts) {
    try {
      if (typeof apiJson === 'function') return apiJson(url, opts);
    } catch (e) {}
    opts = opts || {};
    try {
      return fetch(url, opts).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (d) {
          return { ok: !!r.ok && !(d && d.ok === false), status: r.status, data: d || {} };
        });
      }).catch(function (e) {
        return { ok: false, status: 0, data: { ok: false, error: (e && e.message) ? String(e.message) : 'Could not reach Zivo.' } };
      });
    } catch (e) {
      return Promise.resolve({ ok: false, status: 0, data: { ok: false, error: 'Could not reach Zivo.' } });
    }
  }
  function apiErrText(res, fallback) {
    try { if (typeof apiErr === 'function') return apiErr(res, fallback); } catch (e) {}
    return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
  }

  // Safe accessors for top-level lexical state from index.html.
  function getListenState() { try { return listenState; } catch (e) { return null; } }
  function getListenQueue() { try { return listenQueue; } catch (e) { return null; } }
  function getListenIndex() { try { return listenIndex; } catch (e) { return 0; } }
  function setListenIndex(v) { try { listenIndex = v; } catch (e) {} }
  function getListenAudio() { try { return listenAudio; } catch (e) { return null; } }
  function listenRenderSafe() { try { if (typeof listenRender === 'function') listenRender(); } catch (e) {} }
  function listenCaptionSafe(t) { try { if (typeof listenSetCaption === 'function') listenSetCaption(t); } catch (e) {} }
  function listenStopAudioSafe() { try { if (typeof listenStopAudio === 'function') listenStopAudio(); } catch (e) {} }
  function getVoiceEnabled() { try { return typeof voiceEnabled === 'undefined' ? true : !!voiceEnabled; } catch (e) { return true; } }
  function getVoiceSpeed() { try { return typeof voiceSpeed === 'undefined' ? 1 : voiceSpeed; } catch (e) { return 1; } }
  function getAudioEl() { try { return audioEl || null; } catch (e) { return null; } }
  function setAudioBaseSpeed(v) { try { audioBaseSpeed = v; } catch (e) {} }
  function getVoiceLabState() { try { return voiceLabState || null; } catch (e) { return null; } }
  function getListening() { try { return listenState; } catch (e) { return null; } }
  function normalizeSpeedSafe(raw) {
    try { if (typeof normalizeVoiceSpeed === 'function') return normalizeVoiceSpeed(raw); } catch (e) {}
    var n = Number(raw);
    if (!isFinite(n) || n <= 0) return 1;
    return Math.round(Math.max(0.5, Math.min(2, n)) * 20) / 20;
  }
  function speedDefault() { try { return typeof VOICE_SPEED_DEFAULT === 'number' ? VOICE_SPEED_DEFAULT : 1; } catch (e) { return 1; } }
  function playbackRateSafe(ui, base) {
    try { if (typeof voicePlaybackRate === 'function') return voicePlaybackRate(ui, base); } catch (e) {}
    var u = normalizeSpeedSafe(ui), b = normalizeSpeedSafe(base || 1);
    var r = (u / (b > 0 ? b : 1)) * 1.1;
    return Math.max(0.25, Math.min(4, r));
  }
  function applyPitchSafe(audioEl) {
    try { if (typeof applyPitchPreservation === 'function') { applyPitchPreservation(audioEl); return; } } catch (e) {}
    try { audioEl.preservesPitch = true; } catch (e) {}
    try { audioEl.webkitPreservesPitch = true; } catch (e) {}
  }
  function voiceLangForSpeech(lang) {
    var l = String(lang || 'en').toLowerCase();
    if (l.indexOf('es') === 0) return 'es-ES';
    if (l.indexOf('hi') === 0) return 'hi-IN';
    if (l.indexOf('mr') === 0) return 'mr-IN';
    return 'en-US';
  }
  function normalizeLang(raw) {
    var v = String(raw || '').trim().toLowerCase();
    if (!v) return 'en';
    if (v.indexOf('es') === 0 || v.indexOf('spanish') === 0) return 'es';
    if (v.indexOf('hi') === 0 || v.indexOf('hindi') === 0) return 'hi';
    if (v.indexOf('mr') === 0 || v.indexOf('marathi') === 0) return 'mr';
    return 'en';
  }

  // Port of tts_cache.split_sentences so client and server segment consistently.
  var ABBREV_RE = /^(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|Fig|No|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|U\.S|U\.K|a\.m|p\.m)\.$/i;
  function splitSentences(text) {
    var raw = String(text == null ? '' : text).replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
    if (!raw) return [];
    var out = [];
    var paras = raw.split('\n');
    for (var p = 0; p < paras.length; p++) {
      var para = paras[p].trim();
      if (!para) continue;
      var buf = '', i = 0, n = para.length;
      while (i < n) {
        var ch = para.charAt(i);
        buf += ch;
        if (ch === '.' || ch === '!' || ch === '?' || ch === '\u2026') {
          var j = i + 1;
          while (j < n && '"\'\u201d\u2019)]'.indexOf(para.charAt(j)) >= 0) { buf += para.charAt(j); j++; }
          var rest = para.slice(j);
          var edge = buf.trim();
          var isDecimal = ch === '.' && i > 0 && /[0-9]/.test(para.charAt(i - 1)) && j < n && /[0-9]/.test(para.charAt(j));
          var words = edge.split(/\s+/);
          var last = words.length ? words[words.length - 1] : '';
          var isAbbrev = ABBREV_RE.test(last);
          var isEllipsis = ch === '.' && ((i + 1 < n && para.charAt(i + 1) === '.') || (i > 0 && para.charAt(i - 1) === '.'));
          if (!isDecimal && !isAbbrev && !isEllipsis && (!rest || /\s/.test(rest.charAt(0)))) {
            var seg = buf.trim();
            if (seg) out.push(seg);
            buf = '';
            i = j;
            while (i < n && /\s/.test(para.charAt(i))) i++;
            continue;
          }
          i = j;
          continue;
        }
        i++;
      }
      var tail = buf.trim();
      if (tail) out.push(tail);
    }
    return out.length ? out : [raw];
  }

  // ── CSS injection ────────────────────────────────────────────────────────
  function injectStyles() {
    if (byId('zivoVoicePipelineCss')) return;
    var css = [
      '#listenBar{--listen-caption-size:12.5px}',
      '#listenBar .listen-caption{font-size:var(--listen-caption-size);line-height:1.5}',
      '#listenBar.listen-contrast{border-color:#111;background:#fff;color:#111}',
      'html[data-theme="dark"] #listenBar.listen-contrast{background:#000;border-color:#fff;color:#fff}',
      '#listenBar.listen-contrast .listen-caption{color:#111;font-weight:650;-webkit-line-clamp:5}',
      'html[data-theme="dark"] #listenBar.listen-contrast .listen-caption{color:#fff}',
      '.listen-transcript-panel{margin-top:4px;padding-top:8px;border-top:1px solid var(--line,#e4e4e0);display:flex;flex-direction:column;gap:8px}',
      '.listen-transcript-tools{display:flex;flex-wrap:wrap;gap:6px;align-items:center}',
      '.listen-transcript-list{display:flex;flex-direction:column;gap:4px;max-height:150px;overflow:auto}',
      '.listen-seg-btn{display:flex;gap:8px;align-items:flex-start;width:100%;text-align:left;border:1px solid var(--line,#e4e4e0);border-radius:8px;background:var(--surface,#fff);color:inherit;padding:6px 8px;font:inherit;font-size:12px;line-height:1.4;cursor:pointer}',
      '.listen-seg-btn:hover{border-color:var(--blue,#2c65e9)}',
      '.listen-seg-btn[aria-current="step"]{background:var(--blue-soft,#edf3ff);border-color:var(--blue,#2c65e9);font-weight:650}',
      'html[data-theme="dark"] .listen-seg-btn{background:#12151d;border-color:rgba(255,255,255,.16)}',
      'html[data-theme="dark"] .listen-seg-btn[aria-current="step"]{background:#1a2a47;border-color:#6f9bff}',
      '.listen-seg-time{flex:0 0 auto;font-variant-numeric:tabular-nums;opacity:.75}',
      '.zivo-modal-overlay{position:fixed;inset:0;z-index:190;display:flex;align-items:flex-start;justify-content:center;padding:min(5vh,42px) 14px 22px;background:rgba(10,14,24,.52)}',
      '.zivo-modal-overlay[hidden]{display:none !important}',
      '.zivo-modal-panel{width:min(680px,100%);max-height:calc(100dvh - 44px);overflow:auto;background:var(--surface,#fff);color:var(--ink,#121212);border:1px solid var(--line-strong,#c9c9c3);border-radius:18px;padding:18px}',
      'html[data-theme="dark"] .zivo-modal-panel{background:#14161d;border-color:rgba(255,255,255,.18);color:#eef1f8}',
      '.zivo-modal-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:12px}',
      '.zivo-modal-title{margin:0;font-size:22px;font-weight:800;letter-spacing:-.02em}',
      '.zivo-modal-sub{margin:5px 0 0;font-size:13px;color:var(--muted,#797977)}',
      '.zivo-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}',
      '.zivo-field{display:flex;flex-direction:column;gap:4px;font-size:12px;font-weight:650}',
      '.zivo-input,.zivo-select,.zivo-textarea{border:1px solid var(--line-strong,#c9c9c3);border-radius:8px;background:var(--surface,#fff);color:inherit;padding:8px 10px;font:inherit;font-size:13px}',
      'html[data-theme="dark"] .zivo-input,html[data-theme="dark"] .zivo-select,html[data-theme="dark"] .zivo-textarea{background:#12151d;border-color:rgba(255,255,255,.2);color:#eef1f8}',
      '.zivo-textarea{width:100%;resize:vertical}',
      '.zivo-card-box{border:1px solid var(--line,#e4e4e0);border-radius:12px;padding:12px;background:var(--soft,#f6f6f3)}',
      'html[data-theme="dark"] .zivo-card-box{background:#11141c;border-color:rgba(255,255,255,.12)}',
      '.zivo-big-text{font-size:24px;font-weight:750;line-height:1.25;margin:6px 0}',
      '.zivo-muted{font-size:12px;color:var(--muted,#797977)}',
      '.zivo-grade-row{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:10px}',
      '.zivo-grade-btn{min-height:48px;border:1px solid var(--line-strong,#c9c9c3);border-radius:10px;background:var(--surface,#fff);color:inherit;font:inherit;font-weight:750;cursor:pointer}',
      '.zivo-grade-btn:hover:not(:disabled){border-color:var(--blue,#2c65e9)}',
      '.zivo-grade-btn:disabled{opacity:.45;cursor:default}',
      'html[data-theme="dark"] .zivo-grade-btn{background:#12151d;border-color:rgba(255,255,255,.2)}',
      '.zivo-btn-primary{background:var(--blue,#2c65e9);border-color:var(--blue,#2c65e9);color:#fff}',
      '.zivo-btn-primary:hover:not(:disabled){background:#1d4ed8;border-color:#1d4ed8}',
      '.zivo-chip-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}',
      '.zivo-chip{border:1px solid var(--line-strong,#c9c9c3);border-radius:999px;background:var(--surface,#fff);color:inherit;padding:5px 10px;font:inherit;font-size:12px;cursor:pointer}',
      '.zivo-chip:hover{border-color:var(--blue,#2c65e9)}',
      'html[data-theme="dark"] .zivo-chip{background:#12151d;border-color:rgba(255,255,255,.2)}',
      '.zivo-attempt-list{display:flex;flex-direction:column;gap:4px;margin-top:8px}',
      '.zivo-attempt-row{border:1px solid var(--line,#e4e4e0);border-radius:8px;padding:6px 8px;font-size:12px;line-height:1.45}',
      '.zivo-recap-actions{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0}',
      '.zivo-voice-sample{margin-left:0}',
      '.zivo-transcript-list{display:flex;flex-direction:column;gap:4px;max-height:180px;overflow:auto;margin-top:8px}',
      '.zivo-transcript-row{text-align:left;border:1px solid var(--line,#e4e4e0);border-radius:8px;background:var(--surface,#fff);color:inherit;padding:6px 8px;font:inherit;font-size:12px;line-height:1.45;cursor:pointer}',
      '.zivo-transcript-row[aria-current="step"]{background:var(--blue-soft,#edf3ff);border-color:var(--blue,#2c65e9);font-weight:650}',
      'html[data-theme="dark"] .zivo-transcript-row{background:#12151d;border-color:rgba(255,255,255,.16)}',
      'html[data-theme="dark"] .zivo-transcript-row[aria-current="step"]{background:#1a2a47;border-color:#6f9bff}',
      '.zivo-chapter-row{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}',
      '.zivo-lesson-row{display:flex;gap:8px;align-items:center;justify-content:space-between;flex-wrap:wrap;border:1px solid var(--line,#e4e4e0);border-radius:10px;padding:8px 10px;font-size:12px}',
      '.zivo-lesson-row + .zivo-lesson-row{margin-top:6px}',
      '.zivo-exit-q{border:1px solid var(--line,#e4e4e0);border-radius:8px;padding:8px 10px;font-size:13px}',
      '.zivo-exit-q + .zivo-exit-q{margin-top:6px}',
      '.zivo-exit-q summary{cursor:pointer;font-weight:650}',
      '.zivo-lab-card{display:flex;flex-direction:column;gap:8px}',
      '.zivo-lab-tools{display:flex;flex-direction:column;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--line,#e4e4e0)}',
      '.zivo-status-line{font-size:12px;color:var(--muted,#797977);min-height:16px}',
      '.zivo-spoken-open{white-space:nowrap}',
      '@media(max-width:640px){.zivo-grade-row{grid-template-columns:repeat(2,minmax(0,1fr))}.zivo-big-text{font-size:20px}}'
    ].join('\n');
    var style = document.createElement('style');
    style.id = 'zivoVoicePipelineCss';
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  // ── Shared small audio player helpers ───────────────────────────────────
  var labAudio = null;
  function stopLabAudio() {
    try { if (labAudio) { labAudio.onended = null; labAudio.onerror = null; labAudio.pause(); labAudio.removeAttribute('src'); } } catch (e) {}
  }
  function playAudioB64(b64, opts) {
    try {
      if (!b64) return Promise.resolve(false);
      stopLabAudio();
      if (!labAudio) labAudio = new Audio();
      applyPitchSafe(labAudio);
      var speed = normalizeSpeedSafe((opts && opts.speed) || 1);
      labAudio.src = 'data:audio/wav;base64,' + b64;
      try { labAudio.defaultPlaybackRate = speed; labAudio.playbackRate = speed; } catch (e) {}
      var p = labAudio.play();
      if (p && p.then) return p.then(function () { return true; }).catch(function () { return false; });
      return Promise.resolve(true);
    } catch (e) { return Promise.resolve(false); }
  }
  function speakWithBrowser(text, lang) {
    try {
      if (!window.speechSynthesis || typeof SpeechSynthesisUtterance === 'undefined') return false;
      window.speechSynthesis.cancel();
      var u = new SpeechSynthesisUtterance(String(text || '').slice(0, 800));
      u.lang = voiceLangForSpeech(lang);
      window.speechSynthesis.speak(u);
      return true;
    } catch (e) { return false; }
  }
  function speakTextViaTts(text, opts) {
    opts = opts || {};
    var clean = String(text || '').trim();
    if (!clean) return Promise.resolve(false);
    var payload = { text: clean.slice(0, 6000), speed: Number(opts.speed || 1) };
    if (opts.voice) payload.voice = opts.voice;
    if (opts.language) payload.language = opts.language;
    return apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
      .then(function (res) {
        if (res && res.ok && res.data && res.data.audio_b64) {
          return playAudioB64(res.data.audio_b64, { speed: Number(res.data.speed || opts.speed || 1) });
        }
        return speakWithBrowser(clean, opts.language || 'en');
      }).catch(function () { return speakWithBrowser(clean, opts.language || 'en'); });
  }

  // ── Chat sentence pipeline: fetch wrapper + playAnswer enhancement ───────
  var pendingChatSpeech = null;
  var chatSpeechToken = 0;

  function installFetchWrapper() {
    if (!window.fetch || window.__zivoFetchWrapped) return;
    window.__zivoFetchWrapped = true;
    var origFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : (input && input.url) ? String(input.url) : '';
      var pathOnly = url.split('?')[0];
      var isChat = false;
      try {
        isChat = pathOnly === '/api/chat' || /^https?:\/\/[^/]+\/api\/chat$/.test(pathOnly);
      } catch (e) { isChat = false; }
      // Cloud MiMo TTS is single-shot with significant per-request latency, so chat
      // replies keep the whole-reply audio path (continuous speech, one synthesis)
      // instead of forcing sentence-by-sentence re-synthesis with silent gaps. If a
      // caller explicitly requests speak:'sentences', the server contract and the
      // per-part synced reveal path below still handle it.
      var p = origFetch(input, init);
      if (!isChat || !p || !p.then) return p;
      return p.then(function (res) {
        if (!res || !res.ok) return res;
        try {
          if (typeof Proxy !== 'undefined') {
            return new Proxy(res, {
              get: function (target, prop) {
                if (prop === 'json') {
                  return function () {
                    return target.json().then(function (j) {
                      stashChatSpeech(j);
                      return j;
                    });
                  };
                }
                var v = target[prop];
                return typeof v === 'function' ? v.bind(target) : v;
              }
            });
          }
        } catch (e) {}
        return res;
      });
    };
  }
  function stashChatSpeech(j) {
    try {
      if (!j || typeof j !== 'object') return;
      if (Array.isArray(j.speech_segments) && j.speech_segments.length && j.audio_b64 &&
          (j.speech_more || j.speech_part !== undefined || j.speech_segments.length > 1)) {
        pendingChatSpeech = {
          at: Date.now(),
          messageId: j.assistant_message_id !== undefined ? j.assistant_message_id : null,
          segments: j.speech_segments.slice(),
          part: Number(j.speech_part || 0),
          more: !!j.speech_more,
          audio_b64: j.audio_b64,
          timing: j.speech_timing || null,
          speed: j.voice_speed,
          voice: j.voice || j.tts_voice || null,
          language: j.language || j.voice_language || null,
          reply: j.reply || ''
        };
      } else {
        pendingChatSpeech = null;
      }
    } catch (e) {}
  }

  function installPlayAnswerWrapper() {
    if (typeof window.playAnswer !== 'function' || window.__zivoPlayAnswerWrapped) return;
    window.__zivoPlayAnswerWrapped = true;
    var origPlayAnswer = window.playAnswer;
    window.playAnswer = function (b64, reveal, baseSpeed) {
      var plan = pendingChatSpeech;
      pendingChatSpeech = null;
      if (!plan || !plan.segments || plan.segments.length <= 1 || !plan.audio_b64 || plan.audio_b64 !== b64 || !getVoiceEnabled()) {
        chatSpeechToken++;
        return origPlayAnswer.apply(this, arguments);
      }
      try {
        return playChatSentencePlan(plan, reveal, baseSpeed, origPlayAnswer);
      } catch (e) {
        return origPlayAnswer.apply(this, arguments);
      }
    };
  }

  function chatPartUrl(plan, part, baseSpeed) {
    var qs = 'seg=' + encodeURIComponent(String(part)) +
      '&message_id=' + encodeURIComponent(String(plan.messageId)) +
      '&speed=' + encodeURIComponent(String(normalizeSpeedSafe(baseSpeed || 1)));
    if (plan.voice) qs += '&voice=' + encodeURIComponent(String(plan.voice));
    if (plan.language) qs += '&language=' + encodeURIComponent(String(plan.language));
    return '/api/tts?' + qs;
  }

  function segmentWordRegions(sorted, totalWords) {
    var regions = {};
    if (!sorted || !sorted.length) return regions;
    var counts = sorted.map(function (s) {
      var txt = String((s && s.text) || '').trim();
      return txt ? txt.split(/\s+/).length : 0;
    });
    var sum = counts.reduce(function (a, b) { return a + b; }, 0);
    if (totalWords > 0 && sum === totalWords) {
      var acc = 0;
      sorted.forEach(function (s, k) {
        regions[s.i] = { offset: acc, count: counts[k] };
        acc += counts[k];
      });
      return regions;
    }
    var lens = sorted.map(function (s) { return Math.max(1, String((s && s.text) || '').length); });
    var totalChars = lens.reduce(function (a, b) { return a + b; }, 0) || 1;
    var accChars = 0, prevEnd = 0;
    sorted.forEach(function (s, k) {
      accChars += lens[k];
      var end = k === sorted.length - 1 ? totalWords : Math.round(totalWords * accChars / totalChars);
      end = Math.max(prevEnd, Math.min(totalWords, end));
      regions[s.i] = { offset: prevEnd, count: end - prevEnd };
      prevEnd = end;
    });
    if (totalWords > 0) {
      var lastKey = sorted[sorted.length - 1].i;
      var lastReg = regions[lastKey];
      if (lastReg && lastReg.offset + lastReg.count < totalWords) {
        lastReg.count = totalWords - lastReg.offset;
      }
    }
    return regions;
  }

  function playChatSentencePlan(plan, reveal, baseSpeed, origPlayAnswer) {
    return new Promise(function (resolve) {
      try { if (window.ZivoListen && ZivoListen.state().playing) ZivoListen.pause(); } catch (e) {}
      var au = getAudioEl();
      if (!au) { resolve(origPlayAnswer(plan.audio_b64, reveal, baseSpeed)); return; }
      var sorted = plan.segments.filter(function (s) { return s && typeof s === 'object'; })
        .map(function (s, idx) { return { i: Number(s.i != null ? s.i : idx), text: String(s.text || '') }; })
        .sort(function (a, b) { return a.i - b.i; });
      if (!sorted.length) { resolve(origPlayAnswer(plan.audio_b64, reveal, baseSpeed)); return; }
      try { if (typeof cancelActiveAnswerPlayback === 'function') cancelActiveAnswerPlayback(); } catch (e) {}
      var startPart = Number(plan.part || 0);
      if (sorted[0].i > startPart) startPart = sorted[0].i;
      var maxPart = sorted[sorted.length - 1].i;
      var token = ++chatSpeechToken;
      var settled = false;
      var paused = false;
      var held = null;
      var handle = null;
      var prefetch = {};
      var baseSpd = normalizeSpeedSafe(baseSpeed == null ? speedDefault() : baseSpeed);
      var textByPart = {};
      var totalRevealWords = (reveal && typeof reveal.wordCount === 'number') ? reveal.wordCount : 0;
      sorted.forEach(function (s) { textByPart[s.i] = s.text; });
      var regions = segmentWordRegions(sorted, totalRevealWords);
      setAudioBaseSpeed(baseSpd);
      try { au.onended = null; au.onerror = null; } catch (e) {}
      try { if (typeof setState === 'function') setState('speaking'); } catch (e) {}

      function currentRate(sp) {
        var rate = playbackRateSafe(getVoiceSpeed(), sp);
        return rate;
      }
      function applyRate(sp) {
        try { au.defaultPlaybackRate = currentRate(sp); au.playbackRate = currentRate(sp); } catch (e) {}
        applyPitchSafe(au);
      }
      function settle(reading) {
        if (settled) return;
        settled = true;
        chatSpeechToken++;
        held = null;
        try { au.onended = null; au.onerror = null; } catch (e) {}
        try { au.pause(); } catch (e) {}
        try {
          if (handle && typeof activeAnswerPlay !== 'undefined' && activeAnswerPlay === handle) activeAnswerPlay = null;
        } catch (e) {}
        try {
          if (reveal) {
            if (reading && typeof reveal.startReading === 'function') reveal.startReading();
            else if (typeof reveal.complete === 'function') reveal.complete();
          }
        } catch (e) {}
        try { if (typeof setState === 'function') setState('idle'); } catch (e) {}
        resolve();
      }
      function regionForPart(idx, finalFallback) {
        var reg = regions[idx];
        if (!reg) reg = regions[sorted[sorted.length - 1].i] || { offset: 0, count: totalRevealWords };
        if (finalFallback) return { offset: reg.offset, count: Math.max(0, totalRevealWords - reg.offset) };
        return reg;
      }
      function fetchPart(idx) {
        if (idx === startPart) return Promise.resolve({ audio_b64: plan.audio_b64, audio_sec: 0, speed: plan.speed, timing: plan.timing || null });
        if (prefetch[idx]) return prefetch[idx];
        if (!plan.messageId) return Promise.resolve(null);
        var pr = apiJsonSafe(chatPartUrl(plan, idx, baseSpeed)).then(function (res) {
          if (res && res.ok && res.data && res.data.audio_b64) return res.data;
          return null;
        }).catch(function () { return null; });
        prefetch[idx] = pr;
        return pr;
      }
      function prefetchPart(idx) {
        if (idx > maxPart) return null;
        if (idx === startPart) return null;
        if (!prefetch[idx]) prefetch[idx] = fetchPart(idx);
        return prefetch[idx];
      }
      function playData(data, idx, isFinalFallback) {
        if (token !== chatSpeechToken || settled) return;
        if (!data || !data.audio_b64) { handleFailure(idx); return; }
        if (paused) { held = { data: data, idx: idx, final: !!isFinalFallback }; return; }
        held = null;
        var sp = normalizeSpeedSafe(data.speed == null ? baseSpd : data.speed);
        try { au.onended = null; au.onerror = null; } catch (e) {}
        au.onended = function () {
          if (token !== chatSpeechToken || settled) return;
          if (paused) { settle(false); return; }
          var natural = !!au.ended || (Number(au.duration) > 0 && Number(au.currentTime) >= Number(au.duration) - 0.08);
          if (!natural && au.paused) { settle(false); return; }
          if (isFinalFallback) { settle(false); return; }
          if (idx + 1 <= maxPart) { playPart(idx + 1); return; }
          settle(false);
        };
        au.onerror = function () {
          if (token !== chatSpeechToken || settled) return;
          handleFailure(idx);
        };
        au.src = 'data:audio/wav;base64,' + data.audio_b64;
        try { au.currentTime = 0; } catch (e) {}
        applyRate(sp);
        if (reveal) {
          var reg = regionForPart(idx, isFinalFallback);
          if (typeof reveal.startRegion === 'function') {
            try { reveal.startRegion(au, data.timing || null, reg.offset, reg.count); } catch (e) {}
          } else if (idx === startPart && typeof reveal.startReading === 'function') {
            try { reveal.startReading(); } catch (e) {}
          }
        }
        var playing;
        try { playing = au.play(); } catch (e) { playing = Promise.reject(e); }
        Promise.resolve(playing).catch(function () {
          if (token !== chatSpeechToken || settled) return;
          toastMsg('Audio was blocked. Click "Play answer" on the reply.');
          settle(true);
        });
      }
      function playPart(idx) {
        if (token !== chatSpeechToken || settled) return;
        if (idx > maxPart) { settle(false); return; }
        var p = fetchPart(idx);
        Promise.resolve(p).then(function (data) {
          if (token !== chatSpeechToken || settled) return;
          if (!data || !data.audio_b64) { handleFailure(idx); return; }
          prefetchPart(idx + 1);
          playData(data, idx, false);
        }).catch(function () { if (token === chatSpeechToken && !settled) handleFailure(idx); });
      }
      function handleFailure(idx) {
        if (token !== chatSpeechToken || settled) return;
        // Fallback: synthesize the remaining reply text as one legacy TTS item.
        var remParts = [];
        for (var k = idx; k <= maxPart; k++) {
          if (textByPart[k]) remParts.push(textByPart[k]);
        }
        var remaining = remParts.join(' ').trim();
        if (!remaining) { settle(true); return; }
        apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: remaining.slice(0, 6000), speed: baseSpd }) }).then(function (res) {
          if (token !== chatSpeechToken || settled) return;
          if (res && res.ok && res.data && res.data.audio_b64) {
            playData({ audio_b64: res.data.audio_b64, speed: res.data.speed || baseSpd }, idx, true);
          } else {
            settle(true);
          }
        }).catch(function () { if (token === chatSpeechToken && !settled) settle(true); });
      }
      handle = {
        cancel: function () { settle(false); },
        pause: function () {
          if (settled) return;
          paused = true;
          try { au.pause(); } catch (e) {}
        },
        resume: function () {
          if (settled) return;
          paused = false;
          if (held) {
            var h = held;
            held = null;
            playData(h.data, h.idx, h.final);
            return;
          }
          try {
            if (au.src && !au.ended) {
              var rp = au.play();
              if (rp && typeof rp.catch === 'function') rp.catch(function () {
                if (token !== chatSpeechToken || settled) return;
                toastMsg('Audio was blocked. Click "Play answer" on the reply.');
                settle(true);
              });
            }
          } catch (e) {}
        }
      };
      try { if (typeof activeAnswerPlay !== 'undefined') activeAnswerPlay = handle; } catch (e) {}
      try { au.pause(); } catch (e) {}
      playPart(startPart);
    });
  }

  // ── Listen bar sentence pipeline + transcript panel ─────────────────────
  var listenPipe = null;
  var captionPrefs = { size: 12.5, contrast: 'normal' };
  var CAPTION_KEY = 'zivo-listen-caption';

  function readCaptionPrefs() {
    try {
      var raw = localStorage.getItem(CAPTION_KEY);
      if (!raw) return;
      var obj = JSON.parse(raw);
      if (obj && typeof obj === 'object') {
        var sz = Number(obj.size);
        if (isFinite(sz) && sz >= 10 && sz <= 26) captionPrefs.size = sz;
        captionPrefs.contrast = obj.contrast === 'high' ? 'high' : 'normal';
      }
    } catch (e) {}
  }
  function saveCaptionPrefs() {
    try { localStorage.setItem(CAPTION_KEY, JSON.stringify(captionPrefs)); } catch (e) {}
  }
  function applyCaptionPrefs() {
    var bar = byId('listenBar'), panel = byId('listenTranscriptPanel');
    if (bar) {
      bar.style.setProperty('--listen-caption-size', captionPrefs.size + 'px');
      bar.classList.toggle('listen-contrast', captionPrefs.contrast === 'high');
    }
    if (panel) {
      panel.style.setProperty('--listen-caption-size', captionPrefs.size + 'px');
      panel.classList.toggle('listen-contrast', captionPrefs.contrast === 'high');
    }
    var cbtn = byId('listenContrastToggle');
    if (cbtn) cbtn.setAttribute('aria-pressed', captionPrefs.contrast === 'high' ? 'true' : 'false');
  }

  function formatClock(sec) {
    sec = Math.max(0, Number(sec) || 0);
    var m = Math.floor(sec / 60);
    var s = Math.floor(sec % 60);
    return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }
  function formatSrtTime(sec) {
    sec = Math.max(0, Number(sec) || 0);
    var ms = Math.round((sec - Math.floor(sec)) * 1000);
    var whole = Math.floor(sec);
    var h = Math.floor(whole / 3600), m = Math.floor((whole % 3600) / 60), s = whole % 60;
    return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0') + ',' + String(ms).padStart(3, '0');
  }
  function estimatedSegmentTimes(segments, totalDuration) {
    var list = Array.isArray(segments) ? segments.slice() : [];
    var allTimed = list.length > 0 && list.every(function (s) { return typeof s.start === 'number' && isFinite(s.start) && typeof s.end === 'number' && isFinite(s.end) && s.end >= s.start; });
    if (allTimed) return list.map(function (s) { return { text: String(s.text || ''), start: s.start, end: s.end }; });
    var est = list.map(function (s) {
      var txt = String(s.text || '').trim();
      var words = txt ? txt.split(/\s+/).length : 0;
      return Math.max(1.2, words > 0 ? words / 2.5 : 0.8);
    });
    var sum = est.reduce(function (a, b) { return a + b; }, 0) || 1;
    var scale = (Number(totalDuration) > 0) ? (Number(totalDuration) / sum) : 1;
    var acc = 0;
    return list.map(function (s, i) {
      var d = est[i] * scale;
      var start = acc; acc += d;
      return { text: String(s.text || ''), start: start, end: acc };
    });
  }
  function collectTranscriptSegments(pipe) {
    var st = getListenState();
    var list = [];
    if (pipe && Array.isArray(pipe.segments) && pipe.segments.length) list = pipe.segments;
    else if (st && Array.isArray(st.segments) && st.segments.length) list = st.segments;
    return list.map(function (s, i) {
      return { i: i, text: String(s.text || '').trim(), start: s.start, end: s.end, fracStart: s.fracStart, fracEnd: s.fracEnd };
    }).filter(function (s) { return !!s.text; });
  }
  function renderListenTranscript(force) {
    var listEl = byId('listenTranscriptList');
    if (!listEl) return;
    var pipe = listenPipe;
    var st = getListenState();
    var segs = collectTranscriptSegments(pipe);
    var active = pipe ? Number(pipe.index || 0) : 0;
    var title = (st && st.title) || '';
    var sig = title + '|' + segs.map(function (s) { return s.text; }).join('|') + '|' + active;
    if (!force && listEl.dataset.sig === sig) return;
    listEl.dataset.sig = sig;
    while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
    if (!segs.length) {
      var empty = mk('span', 'zivo-muted', (st && st.loading) ? 'Preparing transcript...' : 'Transcript appears while Zivo reads.');
      listEl.appendChild(empty);
      return;
    }
    var times = estimatedSegmentTimes(segs, (st && st.duration) || 0);
    segs.forEach(function (seg, idx) {
      var t = times[idx] || { start: 0, end: 0 };
      var b = mk('button', 'listen-seg-btn');
      b.type = 'button';
      b.dataset.segIndex = String(idx);
      b.appendChild(mk('span', 'listen-seg-time', formatClock(t.start)));
      b.appendChild(mk('span', 'listen-seg-text', seg.text));
      if (idx === active) {
        b.setAttribute('aria-current', 'step');
        b.classList.add('is-active');
      }
      b.addEventListener('click', function () { seekListenSegment(idx); });
      listEl.appendChild(b);
    });
  }
  function updateTranscriptActive() {
    var listEl = byId('listenTranscriptList');
    if (!listEl) return;
    var active = listenPipe ? Number(listenPipe.index || 0) : 0;
    var btns = listEl.querySelectorAll('button[data-seg-index]');
    if (!btns.length) { renderListenTranscript(false); return; }
    Array.prototype.forEach.call(btns, function (b) {
      var on = Number(b.dataset.segIndex) === active;
      if (on) { b.setAttribute('aria-current', 'step'); b.classList.add('is-active'); }
      else { b.removeAttribute('aria-current'); b.classList.remove('is-active'); }
    });
  }
  function listenTranscriptActiveIndex() {
    return listenPipe ? Number(listenPipe.index || 0) : 0;
  }
  async function seekListenSegment(idx) {
    var pipe = listenPipe;
    var st = getListenState();
    var au = getListenAudio();
    if (!pipe || !st || !au) return;
    var segs = collectTranscriptSegments(pipe);
    if (idx < 0 || idx >= segs.length) return;
    var speed = normalizeSpeedSafe(getVoiceSpeed());
    if (pipe.legacySingle) {
      // Legacy one-file audio: seek by timing start or estimated fraction.
      var timed = (pipe.segments && pipe.segments[idx] && typeof pipe.segments[idx].start === 'number') ? pipe.segments[idx].start : null;
      try {
        if (isFinite(au.duration) && au.duration > 0) {
          if (timed !== null) au.currentTime = Math.min(au.duration - 0.05, Math.max(0, timed));
          else {
            var frac = Number(segs[idx].fracStart);
            if (!isFinite(frac)) frac = idx / Math.max(1, segs.length);
            au.currentTime = Math.min(au.duration - 0.05, Math.max(0, frac * au.duration));
          }
        }
      } catch (e) {}
      pipe.index = idx;
      listenCaptionSafe(segs[idx].text || '');
      updateTranscriptActive();
      try { var p = au.play(); if (p && p.catch) p.catch(function () {}); } catch (e) {}
      return;
    }
    if (idx === Number(pipe.index || 0)) {
      try { au.currentTime = 0; var p2 = au.play(); if (p2 && p2.catch) p2.catch(function () {}); } catch (e) {}
      return;
    }
    var newToken = ++st.token;
    pipe.token = newToken;
    pipe.index = idx;
    pipe.combinedTail = false;
    try { au.onended = null; au.onerror = null; au.ontimeupdate = null; au.pause(); } catch (e) {}
    listenCaptionSafe(segs[idx].text || '');
    renderListenTranscript(true);
    var data = pipe.items && pipe.items[idx];
    if (!data) {
      if (pipe.prefetch && pipe.prefetch[idx]) data = await pipe.prefetch[idx];
      else if (pipe.segments && pipe.segments[idx] && pipe.segments[idx].text) {
        data = await fetchListenSentenceText(pipe.segments[idx].text, speed);
      } else if (pipe.msgId) {
        data = await fetchListenPart(pipe, idx, speed);
      }
    }
    if (newToken !== st.token || listenPipe !== pipe) return;
    if (!data) { listenCaptionSafe('Could not load that part.'); return; }
    pipe.items[idx] = data;
    startListenSegment(pipe, idx, speed, newToken);
  }
  function buildExportData() {
    var st = getListenState();
    var pipe = listenPipe;
    var segs = collectTranscriptSegments(pipe);
    if (!segs.length && st && st.caption) segs = [{ text: st.caption }];
    var times = estimatedSegmentTimes(segs, (st && st.duration) || 0);
    return {
      title: (st && st.title) || 'Zivo listen',
      segments: segs.map(function (s, i) { return { text: s.text, start: times[i] ? times[i].start : 0, end: times[i] ? times[i].end : 0 }; })
    };
  }
  function downloadText(filename, content, mime) {
    try {
      var blob = new Blob([content], { type: mime || 'text/plain;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url; a.download = filename; a.style.display = 'none';
      document.body.appendChild(a); a.click();
      setTimeout(function () { try { a.remove(); URL.revokeObjectURL(url); } catch (e) {} }, 200);
    } catch (e) { toastMsg('Could not export that transcript.'); }
  }
  function exportListenTxt() {
    var data = buildExportData();
    var lines = [data.title, ''].concat(data.segments.map(function (s) { return '[' + formatClock(s.start) + '] ' + s.text; }));
    downloadText('zivo-listen-' + Date.now() + '.txt', lines.join('\n'), 'text/plain;charset=utf-8');
  }
  function exportListenSrt() {
    var data = buildExportData();
    var blocks = data.segments.map(function (s, i) {
      return (i + 1) + '\n' + formatSrtTime(s.start) + ' --> ' + formatSrtTime(s.end) + '\n' + s.text;
    });
    downloadText('zivo-listen-' + Date.now() + '.srt', blocks.join('\n\n') + '\n', 'application/x-subrip;charset=utf-8');
  }
  function ensureListenUi() {
    var bar = byId('listenBar');
    if (!bar) return;
    if (!byId('listenTranscriptToggle')) {
      var controls = bar.querySelector('.listen-controls');
      if (controls) {
        var toggle = mkBtn('Transcript', 'pg-btn is-sm zivo-transcript-toggle', null, { id: 'listenTranscriptToggle', ariaLabel: 'Show or hide transcript' });
        toggle.setAttribute('aria-expanded', 'false');
        toggle.setAttribute('aria-controls', 'listenTranscriptPanel');
        var closeBtn = byId('listenClose');
        if (closeBtn && closeBtn.parentNode === controls) controls.insertBefore(toggle, closeBtn);
        else controls.appendChild(toggle);
        toggle.addEventListener('click', function () {
          var panel = byId('listenTranscriptPanel');
          if (!panel) return;
          var show = panel.hidden;
          panel.hidden = !show;
          toggle.setAttribute('aria-expanded', show ? 'true' : 'false');
          if (show) renderListenTranscript(true);
        });
      }
      var panel = mk('div', 'listen-transcript-panel');
      panel.id = 'listenTranscriptPanel';
      panel.hidden = true;
      var tools = mk('div', 'listen-transcript-tools');
      tools.appendChild(mkBtn('A-', 'pg-btn is-sm', function () { captionPrefs.size = Math.max(10, captionPrefs.size - 1.5); saveCaptionPrefs(); applyCaptionPrefs(); }, { ariaLabel: 'Smaller captions' }));
      tools.appendChild(mkBtn('A+', 'pg-btn is-sm', function () { captionPrefs.size = Math.min(26, captionPrefs.size + 1.5); saveCaptionPrefs(); applyCaptionPrefs(); }, { ariaLabel: 'Larger captions' }));
      var cbtn = mkBtn('High contrast', 'pg-btn is-sm', function () {
        captionPrefs.contrast = captionPrefs.contrast === 'high' ? 'normal' : 'high';
        saveCaptionPrefs(); applyCaptionPrefs();
      }, { id: 'listenContrastToggle', ariaLabel: 'Toggle high contrast captions' });
      cbtn.setAttribute('aria-pressed', 'false');
      tools.appendChild(cbtn);
      tools.appendChild(mkBtn('TXT', 'pg-btn is-sm', exportListenTxt, { id: 'listenExportTxt', ariaLabel: 'Export transcript as TXT' }));
      tools.appendChild(mkBtn('SRT', 'pg-btn is-sm', exportListenSrt, { id: 'listenExportSrt', ariaLabel: 'Export transcript as SRT' }));
      panel.appendChild(tools);
      var list = mk('div', 'listen-transcript-list');
      list.id = 'listenTranscriptList';
      panel.appendChild(list);
      bar.appendChild(panel);
      readCaptionPrefs();
      applyCaptionPrefs();
      renderListenTranscript(true);
    } else {
      applyCaptionPrefs();
    }
  }

  function clearListenPipe() {
    if (listenPipe) {
      try { listenPipe.prefetch = {}; } catch (e) {}
    }
    listenPipe = null;
    var list = byId('listenTranscriptList');
    if (list) { list.dataset.sig = ''; }
  }

  async function fetchListenSentenceText(text, speed) {
    try {
      var res = await apiJsonSafe('/api/tts', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: String(text || ''), speed: speed })
      });
      if (res && res.ok && res.data && res.data.audio_b64) {
        return { audio_b64: res.data.audio_b64, adur: res.data.audio_sec || 0, speed: res.data.speed || speed, timing: res.data.timing || null, text: text };
      }
      return null;
    } catch (e) { return null; }
  }
  async function fetchListenPart(pipe, idx, speed) {
    if (!pipe || !pipe.msgId) return null;
    try {
      var qs = 'seg=' + encodeURIComponent(String(idx)) +
        '&message_id=' + encodeURIComponent(String(pipe.msgId)) +
        '&speed=' + encodeURIComponent(String(speed));
      var lang = pipe.language || pipe.lang ||
        (pipe.item && (pipe.item.voice_language || pipe.item.language)) || '';
      if (lang) qs += '&language=' + encodeURIComponent(String(lang));
      var res = await apiJsonSafe('/api/tts?' + qs);
      if (res && res.ok && res.data && res.data.audio_b64) {
        if (res.data.text && pipe.segments[idx] && !pipe.segments[idx].text) pipe.segments[idx].text = res.data.text;
        return { audio_b64: res.data.audio_b64, adur: res.data.adur || res.data.audio_sec || 0, speed: res.data.speed || speed, timing: res.data.timing || null, text: res.data.text || '' };
      }
      return null;
    } catch (e) { return null; }
  }
  function prefetchListenSegment(pipe, idx, speed) {
    if (!pipe || idx < 0) return null;
    if (pipe.segments && idx >= pipe.segments.length && !pipe.msgId) return null;
    if (pipe.items && pipe.items[idx]) return Promise.resolve(pipe.items[idx]);
    if (pipe.prefetch && pipe.prefetch[idx]) return pipe.prefetch[idx];
    if (pipe.msgId && (!pipe.segments || !pipe.segments[idx] || !pipe.segments[idx].text)) {
      if (typeof pipe.partCount === 'number' && idx >= pipe.partCount) return null;
      if (pipe.maxPart !== undefined && idx > pipe.maxPart) return null;
    }
    var seg = pipe.segments ? pipe.segments[idx] : null;
    if (seg && !seg.text && pipe.msgId) {
      var p = fetchListenPart(pipe, idx, speed);
      pipe.prefetch[idx] = p;
      return p;
    }
    if (!seg || !seg.text) return null;
    var sp = fetchListenSentenceText(seg.text, speed);
    pipe.prefetch[idx] = sp;
    return sp;
  }
  function updateListenTranscriptSegments(pipe) {
    var st = getListenState();
    if (!pipe || !st) return;
    var totalChars = 0;
    pipe.segments.forEach(function (s) { totalChars += Math.max(1, String(s.text || '').length); });
    if (!totalChars) totalChars = 1;
    var acc = 0;
    var display = pipe.segments.map(function (s, idx) {
      var txt = String(s.text || '');
      var fracStart = acc / totalChars;
      acc += Math.max(1, txt.length);
      return { text: txt, start: (typeof s.start === 'number' ? s.start : null), end: (typeof s.end === 'number' ? s.end : null),
        fracStart: fracStart, fracEnd: Math.min(1, acc / totalChars), index: idx };
    });
    st.segments = display;
    renderListenTranscript(true);
  }
  function startListenSegment(pipe, idx, speed, token) {
    var st = getListenState();
    var au = getListenAudio();
    if (!st || !au || !pipe) return;
    if (token == null) token = pipe.token;
    if (token !== st.token) return;
    var data = pipe.items[idx];
    if (!data || !data.audio_b64) {
      st.loading = false; st.playing = false; st.paused = false;
      st.error = 'Voice is unavailable right now.';
      listenCaptionSafe('Could not read that aloud: ' + st.error);
      listenRenderSafe();
      return;
    }
    pipe.index = idx;
    st.segments = st.segments || [];
    var segText = (pipe.segments && pipe.segments[idx] && pipe.segments[idx].text) || data.text || '';
    st.loading = false;
    st.playing = true;
    st.paused = false;
    st.error = '';
    listenCaptionSafe(segText);
    updateTranscriptActive();
    try { au.onended = null; au.onerror = null; au.ontimeupdate = null; } catch (e) {}
    au.onended = function () {
      if (token !== st.token || listenPipe !== pipe) return;
      listenAdvance(pipe, token, speed);
    };
    au.onerror = function () {
      if (token !== st.token || listenPipe !== pipe) return;
      handleListenSegmentError(pipe, token, speed, idx);
    };
    au.ontimeupdate = function () {
      if (token !== st.token || listenPipe !== pipe) return;
      if (segText) listenCaptionSafe(segText);
    };
    au.src = 'data:audio/wav;base64,' + data.audio_b64;
    var base = normalizeSpeedSafe(data.speed == null ? speed : data.speed);
    try {
      au.defaultPlaybackRate = playbackRateSafe(getVoiceSpeed(), base);
      au.playbackRate = playbackRateSafe(getVoiceSpeed(), base);
    } catch (e) {}
    applyPitchSafe(au);
    try { au.currentTime = 0; } catch (e) {}
    listenRenderSafe();
    var playing;
    try { playing = au.play(); } catch (e) { playing = Promise.reject(e); }
    Promise.resolve(playing).then(function () {
      if (token !== st.token || listenPipe !== pipe) return;
      st.loading = false; st.playing = true; st.paused = false;
      listenRenderSafe();
    }).catch(function () {
      if (token !== st.token || listenPipe !== pipe) return;
      st.loading = false; st.playing = false; st.paused = true;
      listenRenderSafe();
      toastMsg('Audio was blocked. Press Play on the Listen bar.');
    });
    prefetchListenSegment(pipe, idx + 1, speed);
  }
  function finishListenChain(token) {
    var st = getListenState();
    if (!st || token !== st.token) return;
    st.playing = false; st.paused = false; st.loading = false;
    try {
      if (typeof listenOnEnded === 'function') { listenOnEnded(token); return; }
    } catch (e) {}
    var q = getListenQueue();
    var idx = Number(getListenIndex()) || 0;
    if (q && idx + 1 < q.length && typeof window.listenPlayIndex === 'function') {
      window.listenPlayIndex(idx + 1);
      return;
    }
    listenRenderSafe();
    listenCaptionSafe('');
  }
  async function listenAdvance(pipe, token, speed) {
    var st = getListenState();
    if (!st || token !== st.token || listenPipe !== pipe) return;
    if (pipe.combinedTail) { finishListenChain(token); return; }
    var next = Number(pipe.index || 0) + 1;
    var segCount = pipe.segments ? pipe.segments.length : 0;
    if (pipe.msgId && typeof pipe.partCount === 'number' && segCount < pipe.partCount) segCount = pipe.partCount;
    if (next >= segCount) { finishListenChain(token); return; }
    var data = pipe.items && pipe.items[next];
    if (!data) data = prefetchListenSegment(pipe, next, speed) ? await prefetchListenSegment(pipe, next, speed) : null;
    if (token !== st.token || listenPipe !== pipe) return;
    if (data && data.audio_b64) {
      pipe.items[next] = data;
      startListenSegment(pipe, next, speed, token);
      prefetchListenSegment(pipe, next + 1, speed);
      return;
    }
    handleListenSegmentError(pipe, token, speed, next);
  }
  async function handleListenSegmentError(pipe, token, speed, idx) {
    var st = getListenState();
    if (!st || token !== st.token || listenPipe !== pipe) return;
    var tailParts = [];
    for (var k = idx; k < pipe.segments.length; k++) {
      if (pipe.segments[k] && pipe.segments[k].text) tailParts.push(pipe.segments[k].text);
    }
    var tail = tailParts.join(' ').trim();
    if (tail && !pipe.combinedTail) {
      var data = await fetchListenSentenceText(tail, speed);
      if (token !== st.token || listenPipe !== pipe) return;
      if (data && data.audio_b64) {
        pipe.combinedTail = true;
        pipe.items[idx] = data;
        startListenSegment(pipe, idx, speed, token);
        return;
      }
    }
    st.loading = false; st.playing = false; st.paused = false;
    st.error = 'Audio playback failed.';
    listenCaptionSafe('Audio playback failed.');
    listenRenderSafe();
  }
  async function legacyListenPlay(pipe, item, speed, token) {
    var st = getListenState();
    if (!st || token !== st.token) return;
    var res;
    try {
      var listenText = String(item.text || '').trim();
      if (listenText) {
        res = await apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: listenText, speed: speed }) });
      } else if (item.messageId !== null && item.messageId !== undefined) {
        res = await apiJsonSafe('/api/tts?message_id=' + encodeURIComponent(String(item.messageId)) + '&speed=' + encodeURIComponent(String(speed)));
      } else {
        res = await apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: '', speed: speed }) });
      }
    } catch (e) { res = { ok: false, data: { error: 'Voice is unavailable right now.' } }; }
    if (token !== st.token) return;
    if (!res || !res.ok || !res.data || !res.data.audio_b64) {
      st.loading = false; st.playing = false; st.paused = false;
      st.error = apiErrText(res, 'Voice is unavailable right now.');
      listenCaptionSafe('Could not read that aloud: ' + st.error);
      listenRenderSafe();
      toastMsg('Could not read that aloud: ' + st.error);
      return;
    }
    var d = res.data;
    var text = String(d.text || item.text || '');
    pipe.legacySingle = true;
    pipe.segments = [{ i: 0, text: text, start: d.timing && Array.isArray(d.timing.segments) && d.timing.segments[0] ? d.timing.segments[0].start : null, end: null }];
    if (Array.isArray(d.segments) && d.segments.length) {
      pipe.segments = d.segments.map(function (s, i) { return { i: i, text: String(s.text || ''), start: s.start, end: s.end }; });
    } else if (text) {
      var parts = splitSentences(text);
      if (parts.length > 1) pipe.segments = parts.map(function (t, i) { return { i: i, text: t, start: null, end: null }; });
    }
    st.duration = Number(d.audio_sec) || 0;
    pipe.items = [{ audio_b64: d.audio_b64, adur: d.audio_sec || 0, speed: d.speed || speed, timing: d.timing || null, text: text }];
    updateListenTranscriptSegments(pipe);
    var au = getListenAudio();
    if (!au) return;
    st.loading = false; st.playing = true; st.paused = false; st.error = '';
    try { au.onended = null; au.onerror = null; au.ontimeupdate = null; } catch (e) {}
    var segs = pipe.segments || [];
    function updateLegacyPos(t) {
      var curIdx = 0;
      var dur = (isFinite(au.duration) && au.duration > 0) ? au.duration : (Number(st.duration) || 0);
      if (segs.length > 1) {
        var timedAll = segs.every(function (s) { return typeof s.start === 'number' && isFinite(s.start); });
        if (timedAll) { for (var i = 0; i < segs.length; i++) { if (t >= segs[i].start - 0.02) curIdx = i; else break; } }
        else if (dur > 0) {
          var frac = Math.max(0, Math.min(0.9999, t / dur));
          var total = segs.reduce(function (a, s) { return a + Math.max(1, String(s.text || '').length); }, 0) || 1;
          var acc = 0;
          for (var j = 0; j < segs.length; j++) { acc += Math.max(1, String(segs[j].text || '').length) / total; if (frac <= acc) { curIdx = j; break; } curIdx = j; }
        }
      }
      pipe.index = curIdx;
      if (segs[curIdx] && segs[curIdx].text) listenCaptionSafe(segs[curIdx].text);
      updateTranscriptActive();
    }
    au.onended = function () { if (token !== st.token || listenPipe !== pipe) return; finishListenChain(token); };
    au.onerror = function () {
      if (token !== st.token || listenPipe !== pipe) return;
      st.loading = false; st.playing = false; st.paused = false;
      st.error = 'Audio playback failed.';
      listenCaptionSafe('Audio playback failed.');
      listenRenderSafe();
    };
    au.ontimeupdate = function () { if (token !== st.token || listenPipe !== pipe) return; updateLegacyPos(Number(au.currentTime) || 0); };
    au.src = 'data:audio/wav;base64,' + d.audio_b64;
    var base = normalizeSpeedSafe(d.speed == null ? speed : d.speed);
    try { au.defaultPlaybackRate = playbackRateSafe(getVoiceSpeed(), base); au.playbackRate = playbackRateSafe(getVoiceSpeed(), base); } catch (e) {}
    applyPitchSafe(au);
    try { au.currentTime = 0; } catch (e) {}
    listenCaptionSafe(segs[0] ? segs[0].text : text);
    listenRenderSafe();
    var playing;
    try { playing = au.play(); } catch (e) { playing = Promise.reject(e); }
    Promise.resolve(playing).then(function () {
      if (token !== st.token) return;
      st.loading = false; st.playing = true; st.paused = false;
      listenRenderSafe();
    }).catch(function () {
      if (token !== st.token) return;
      st.loading = false; st.playing = false; st.paused = true;
      listenRenderSafe();
      toastMsg('Audio was blocked. Press Play on the Listen bar.');
    });
  }

  async function voiceListenPlayIndex(i) {
    var q = getListenQueue(), st = getListenState(), au = getListenAudio();
    if (!q || !st || !au) return;
    if (!q.length) { listenRenderSafe(); return; }
    var len = q.length;
    i = ((Number(i) % len) + len) % len;
    setListenIndex(i);
    ensureListenUi();
    var token = ++st.token;
    clearListenPipe();
    listenStopAudioSafe();
    var item = q[i];
    st.loading = true; st.playing = false; st.paused = false; st.segments = []; st.duration = 0; st.error = ''; st.title = item.title || 'This chat';
    listenCaptionSafe('');
    listenRenderSafe();
    var speed = normalizeSpeedSafe(getVoiceSpeed());
    var pipe = { token: token, item: item, segments: [], index: 0, items: {}, prefetch: {}, legacySingle: false, combinedTail: false, msgId: item.messageId, partCount: null };
    listenPipe = pipe;
    renderListenTranscript(true);
    var texts = item.text ? splitSentences(item.text) : [];
    if (texts.length) {
      pipe.segments = texts.map(function (t, idx) { return { i: idx, text: t, start: null, end: null }; });
      updateListenTranscriptSegments(pipe);
      // One continuous synthesis for the whole reply (cloud MiMo latency makes
      // sentence-by-sentence synthesis pause between sentences). Sentence
      // segments stay in the transcript and seek/caption off the timing metadata.
      await legacyListenPlay(pipe, item, speed, token);
      return;
    }
    // Cloud MiMo latency makes sentence-by-sentence synthesis pause between every
    // sentence; listen to one continuous whole-reply WAV and keep sentence segments
    // only for captions, transcript seeking and TXT/SRT export.
    await legacyListenPlay(pipe, item, speed, token);
  }

  // ── Reading and speaking lab enhancements ───────────────────────────────
  var readingState = { lang: 'all', attempts: [], attemptsKey: '', attemptsLoading: false, lastResultSig: '' };
  var drillState = { language: 'es', level: 'beginner', scenario: 'cafe', drillId: '', opening: '', reply: '', correction: null, gloss: '', learnerText: '', attempts: [], busy: false, status: '', rec: null, stream: null, chunks: [] };
  var lessonState = { busy: false, status: '', lessons: [], pollTimers: {}, current: null };

  function currentReadingLanguage() {
    var sel = byId('zivoReadingLang');
    var raw = sel ? sel.value : readingState.lang;
    return raw || 'all';
  }
  function readingLangForTts() {
    var lang = currentReadingLanguage();
    if (lang !== 'all') return lang;
    try {
      var st = getVoiceLabState();
      var sel = byId('rcPassageSelect');
      if (st && Array.isArray(st.passages) && sel && sel.value) {
        var p = st.passages.find(function (x) { return String(x.id) === String(sel.value); });
        if (p && p.language) return normalizeLang(p.language);
      }
    } catch (e) {}
    return 'en';
  }
  function refreshReadingAttempts(force) {
    var lang = currentReadingLanguage();
    var key = lang;
    if (!force && readingState.attemptsKey === key && readingState.attempts.length) {
      renderReadingAttempts();
      return;
    }
    if (readingState.attemptsLoading) return;
    readingState.attemptsLoading = true;
    var url = '/api/reading/attempts?limit=10' + (lang !== 'all' ? '&language=' + encodeURIComponent(lang) : '');
    apiJsonSafe(url).then(function (res) {
      readingState.attemptsLoading = false;
      if (res && res.ok && res.data) {
        readingState.attempts = Array.isArray(res.data.attempts) ? res.data.attempts : [];
        readingState.attemptsKey = key;
      }
      renderReadingAttempts();
    }).catch(function () { readingState.attemptsLoading = false; });
  }
  function renderReadingAttempts() {
    var host = byId('zivoReadingAttempts');
    if (!host) return;
    while (host.firstChild) host.removeChild(host.firstChild);
    host.appendChild(mk('div', 'set-subhead', 'Recent reading attempts'));
    if (!readingState.attempts.length) {
      host.appendChild(mk('p', 'zivo-muted', 'No reading attempts saved yet. Record a reading to see accuracy and pace here.'));
      return;
    }
    var list = mk('div', 'zivo-attempt-list');
    readingState.attempts.slice(0, 10).forEach(function (a) {
      var row = mk('div', 'zivo-attempt-row');
      var bits = [String(a.accuracy_percent) + '%', String(Math.round(Number(a.wpm) || 0)) + ' wpm'];
      if (a.language) bits.push(String(a.language).toUpperCase());
      if (a.passage_id) bits.push('Passage: ' + String(a.passage_id));
      if (a.created_at) {
        try { bits.push(new Date(a.created_at).toLocaleDateString()); } catch (e) {}
      }
      row.textContent = bits.join(' · ');
      list.appendChild(row);
    });
    host.appendChild(list);
  }
  function updateReadingLanguagePassages(lang) {
    var url = lang === 'all' ? '/api/reading/passages' : '/api/reading/passages?language=' + encodeURIComponent(lang);
    apiJsonSafe(url).then(function (res) {
      if (!res || !res.ok || !res.data || !Array.isArray(res.data.passages)) return;
      var passages = res.data.passages;
      try {
        var st = getVoiceLabState();
        if (st) st.passages = passages;
      } catch (e) {}
      var sel = byId('rcPassageSelect');
      if (sel) {
        var current = sel.value;
        while (sel.options.length > 1) sel.remove(1);
        passages.forEach(function (p) {
          var o = document.createElement('option');
          o.value = String(p.id || '');
          o.textContent = String(p.title || p.id || 'Passage') + ' · ' + String(p.level || 'short') + ' · ' + String(p.language || 'en').toUpperCase();
          sel.appendChild(o);
        });
        if (current && Array.prototype.some.call(sel.options, function (o) { return o.value === current; })) sel.value = current;
      }
      var expArea = byId('rcExpected');
      if (expArea && !String(expArea.value || '').trim() && passages.length) {
        expArea.value = String(passages[0].text || '');
        try { expArea.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
      }
      refreshReadingAttempts(true);
    }).catch(function () {});
  }
  function slowReplayWords() {
    var words = [];
    function add(w) {
      w = String(w || '').trim().replace(/^["'\s]+|["'\s]+$/g, '');
      if (!w) return;
      if (words.indexOf(w) < 0 && words.length < 8) words.push(w);
    }
    try {
      var st = getVoiceLabState();
      var r = st && st.readingResult;
      if (r) {
        (r.misread || []).forEach(function (m) { add(m && m.expected); });
        (r.missing || []).forEach(function (m) { add(m && m.word); });
      }
    } catch (e) {}
    // Parse the rendered reading result DOM as a fallback and cross-check.
    var box = byId('readingResult');
    if (box) {
      var txt = String(box.textContent || '');
      var re = /Heard "([^"]+)" for "([^"]+)"/g;
      var m;
      while ((m = re.exec(txt)) !== null) add(m[2]);
      var re2 = /Missed:\s*([^\u00b7]+)/g;
      while ((m = re2.exec(txt)) !== null) add(m[1]);
    }
    return words;
  }
  function enhanceReadingCard() {
    var exp = byId('rcExpected');
    if (!exp) return;
    var card = exp.closest ? exp.closest('.pg-card') : null;
    if (!card) return;
    var extra = byId('zivoReadingExtra');
    if (!extra) {
      extra = mk('div', 'zivo-lab-tools');
      extra.id = 'zivoReadingExtra';
      var row = mk('div', 'zivo-row');
      var langLabel = mk('label', 'zivo-field', 'Practice language');
      var langSel = document.createElement('select');
      langSel.id = 'zivoReadingLang';
      langSel.className = 'zivo-select';
      [['all', 'All languages'], ['en', 'English'], ['es', 'Spanish'], ['hi', 'Hindi'], ['mr', 'Marathi']].forEach(function (x) {
        var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; langSel.appendChild(o);
      });
      langSel.value = readingState.lang;
      langSel.addEventListener('change', function () {
        readingState.lang = langSel.value;
        readingState.attemptsKey = '';
        updateReadingLanguagePassages(readingState.lang);
        refreshReadingAttempts(true);
      });
      langLabel.appendChild(langSel);
      row.appendChild(langLabel);
      var hearBtn = mkBtn('Hear model', 'pg-btn is-sm is-primary', function () {
        var ta = byId('rcExpected');
        var text = String(ta ? ta.value : '').trim();
        if (!text) {
          try { var st = getVoiceLabState(); if (st && st.readingExpected) text = String(st.readingExpected); } catch (e) {}
        }
        if (!text) { toastMsg('Choose or type a passage first.'); return; }
        setText(byId('zivoReadingStatus'), 'Playing model...');
        speakTextViaTts(text.slice(0, 2000), { speed: 1, language: readingLangForTts() }).then(function (ok) {
          setText(byId('zivoReadingStatus'), ok ? 'Model played.' : 'Voice is unavailable right now.');
        });
      }, { id: 'zivoHearModelBtn', ariaLabel: 'Hear the passage read as a model' });
      row.appendChild(hearBtn);
      var status = mk('span', 'zivo-status-line');
      status.id = 'zivoReadingStatus';
      row.appendChild(status);
      extra.appendChild(row);
      var chipsWrap = mk('div', 'zivo-chip-row');
      chipsWrap.id = 'zivoSlowChips';
      extra.appendChild(chipsWrap);
      var attempts = mk('div', '');
      attempts.id = 'zivoReadingAttempts';
      extra.appendChild(attempts);
      card.appendChild(extra);
      refreshReadingAttempts(true);
    }
    var chips = byId('zivoSlowChips');
    var box = byId('readingResult');
    var resultSig = box ? String(box.textContent || '').slice(0, 400) : '';
    if (resultSig !== readingState.lastResultSig) {
      readingState.lastResultSig = resultSig;
      if (box) refreshReadingAttempts(true);
    }
    if (chips) {
      var words = slowReplayWords();
      var sig = words.join('|');
      if (chips.dataset.sig !== sig) {
        chips.dataset.sig = sig;
        while (chips.firstChild) chips.removeChild(chips.firstChild);
        if (words.length) {
          chips.appendChild(mk('span', 'zivo-muted', 'Practice slowly (0.7x):'));
          words.forEach(function (w) {
            var b = mkBtn('Say "' + w + '"', 'zivo-chip', function () {
              setText(byId('zivoReadingStatus'), 'Playing "' + w + '" slowly...');
              speakTextViaTts(w, { speed: 0.7, language: readingLangForTts() }).then(function (ok) {
                setText(byId('zivoReadingStatus'), ok ? 'Played slowly.' : 'Voice is unavailable right now.');
              });
            }, { ariaLabel: 'Play word ' + w + ' slowly at 0.7 speed' });
            b.dataset.slowWord = w;
            chips.appendChild(b);
          });
        }
      }
    }
  }

  function renderDrillState() {
    var replyEl = byId('zivoDrillReply');
    var corrEl = byId('zivoDrillCorrection');
    var glossEl = byId('zivoDrillGloss');
    var statusEl = byId('zivoDrillStatus');
    var micBtn = byId('zivoDrillMicBtn');
    if (replyEl) setText(replyEl, drillState.reply || drillState.opening || '');
    if (glossEl) setText(glossEl, drillState.gloss ? ('Gloss: ' + drillState.gloss) : '');
    if (statusEl) setText(statusEl, drillState.status || '');
    if (micBtn) {
      micBtn.textContent = drillState.rec ? 'Stop mic and send' : 'Answer by mic';
      micBtn.disabled = !!drillState.busy;
    }
    if (corrEl) {
      while (corrEl.firstChild) corrEl.removeChild(corrEl.firstChild);
      if (drillState.correction && typeof drillState.correction === 'object') {
        var c = drillState.correction;
        if (c.corrected) corrEl.appendChild(mk('div', '', 'Suggested phrasing: ' + String(c.corrected)));
        var notes = Array.isArray(c.notes) ? c.notes : [];
        if (notes.length) {
          var ul = mk('ul', 'today-list');
          notes.forEach(function (n) { ul.appendChild(mk('li', '', String(n))); });
          corrEl.appendChild(ul);
        }
      }
    }
    renderDrillAttempts();
    var sendBtn = byId('zivoDrillSendBtn');
    if (sendBtn) sendBtn.disabled = !!drillState.busy;
    var startBtn = byId('zivoDrillStartBtn');
    if (startBtn) startBtn.disabled = !!drillState.busy;
    var hearBtn = byId('zivoDrillHearBtn');
    if (hearBtn) hearBtn.disabled = !drillState.reply;
  }
  function renderDrillAttempts() {
    var host = byId('zivoDrillAttempts');
    if (!host) return;
    while (host.firstChild) host.removeChild(host.firstChild);
    host.appendChild(mk('div', 'set-subhead', 'Recent tries'));
    if (!drillState.attempts.length) {
      host.appendChild(mk('p', 'zivo-muted', 'No drill attempts for this language yet.'));
      return;
    }
    var list = mk('div', 'zivo-attempt-list');
    drillState.attempts.slice(0, 8).forEach(function (a) {
      var row = mk('div', 'zivo-attempt-row');
      var when = '';
      if (a.created_at) { try { when = ' · ' + new Date(a.created_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); } catch (e) {} }
      row.textContent = 'You: ' + String(a.learner_text || '') + ' | Zivo: ' + String(a.reply || a.reply_text || '') + when;
      list.appendChild(row);
    });
    host.appendChild(list);
  }
  function refreshDrillAttempts() {
    var lang = drillState.language;
    apiJsonSafe('/api/language/drill/attempts?limit=10&language=' + encodeURIComponent(lang)).then(function (res) {
      if (res && res.ok && res.data) {
        drillState.attempts = Array.isArray(res.data.attempts) ? res.data.attempts : [];
        renderDrillAttempts();
      }
    }).catch(function () {});
  }
  function drillPayload() {
    var langSel = byId('zivoDrillLang'), lvlSel = byId('zivoDrillLevel'), scenInp = byId('zivoDrillScenario');
    if (langSel) drillState.language = normalizeLang(langSel.value);
    if (lvlSel) drillState.level = lvlSel.value || 'beginner';
    if (scenInp) drillState.scenario = String(scenInp.value || '').trim() || 'cafe';
    return {
      drill_id: drillState.drillId || undefined,
      language: drillState.language,
      level: drillState.level,
      scenario: drillState.scenario
    };
  }
  function startDrill() {
    if (drillState.busy) return;
    drillState.busy = true; drillState.status = 'Starting drill...';
    renderDrillState();
    var p = drillPayload();
    apiJsonSafe('/api/language/drill/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ language: p.language, level: p.level, scenario: p.scenario }) })
      .then(function (res) {
        drillState.busy = false;
        if (!res || !res.ok || !res.data || !res.data.ok) {
          drillState.status = apiErrText(res, 'Could not start the drill.');
          renderDrillState(); return;
        }
        var d = res.data;
        drillState.drillId = d.drill_id || '';
        drillState.opening = d.opening || d.reply || '';
        drillState.reply = d.opening || d.reply || '';
        drillState.gloss = d.gloss || '';
        drillState.correction = null;
        drillState.status = 'Reply in ' + String(d.language || p.language).toUpperCase() + '.';
        renderDrillState();
        refreshDrillAttempts();
      }).catch(function () { drillState.busy = false; drillState.status = 'Could not start the drill.'; renderDrillState(); });
  }
  function submitDrill(extra) {
    if (drillState.busy) return;
    var p = drillPayload();
    var payload = Object.assign({ language: p.language, level: p.level, scenario: p.scenario }, extra || {});
    if (p.drill_id) payload.drill_id = p.drill_id;
    drillState.busy = true; drillState.status = 'Zivo is replying...';
    renderDrillState();
    apiJsonSafe('/api/language/drill/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
      .then(function (res) {
        drillState.busy = false;
        if (!res || !res.ok || !res.data || !res.data.ok) {
          drillState.status = apiErrText(res, 'Could not send that answer.');
          renderDrillState(); return;
        }
        var d = res.data;
        drillState.drillId = d.drill_id || drillState.drillId;
        drillState.reply = d.reply || '';
        drillState.correction = d.correction || {};
        drillState.gloss = d.gloss || '';
        drillState.learnerText = d.learner_text || extra && extra.learner_text || '';
        drillState.status = 'Saved attempt. Keep the conversation going.';
        var inp = byId('zivoDrillInput');
        if (inp) inp.value = '';
        renderDrillState();
        refreshDrillAttempts();
      }).catch(function () { drillState.busy = false; drillState.status = 'Could not send that answer.'; renderDrillState(); });
  }
  function blobToB64(blob) {
    return new Promise(function (resolve, reject) {
      try {
        var fr = new FileReader();
        fr.onload = function () { var s = String(fr.result || ''); resolve(s.split(',')[1] || ''); };
        fr.onerror = function () { reject(fr.error || new Error('read failed')); };
        fr.readAsDataURL(blob);
      } catch (e) { reject(e); }
    });
  }
  async function toggleDrillMic() {
    if (drillState.rec) {
      try { drillState.rec.stop(); } catch (e) {}
      return;
    }
    if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') {
      drillState.status = 'Microphone recording is not available in this browser. Type your answer instead.';
      renderDrillState();
      return;
    }
    try {
      var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      var rec = new MediaRecorder(stream);
      var chunks = [];
      drillState.rec = rec; drillState.stream = stream; drillState.chunks = chunks;
      drillState.status = 'Recording... press again to stop and send.';
      renderDrillState();
      rec.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
      rec.onstop = function () {
        var mime = rec.mimeType || 'audio/webm';
        drillState.rec = null;
        try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
        drillState.stream = null;
        var blob = new Blob(chunks, { type: mime });
        blobToB64(blob).then(function (b64) {
          submitDrill({ audio_b64: b64, mime: mime });
        }).catch(function () { drillState.status = 'Could not process that recording.'; renderDrillState(); });
      };
      rec.start();
    } catch (e) {
      drillState.status = 'Microphone unavailable or permission denied.';
      renderDrillState();
    }
  }
  function buildDrillCard() {
    var card = mk('section', 'pg-card zivo-lab-card');
    card.id = 'zivoDrillCard';
    card.appendChild(mk('h2', 'pg-card-title', 'Language drills'));
    card.appendChild(mk('p', 'pg-card-sub', 'Practise a short roleplay in English, Spanish, Hindi or Marathi. Replies use a bounded built-in fallback and save each try.'));
    var row = mk('div', 'zivo-row');
    var l1 = mk('label', 'zivo-field', 'Language');
    var langSel = document.createElement('select'); langSel.id = 'zivoDrillLang'; langSel.className = 'zivo-select';
    [['en', 'English'], ['es', 'Spanish'], ['hi', 'Hindi'], ['mr', 'Marathi']].forEach(function (x) { var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; langSel.appendChild(o); });
    langSel.value = drillState.language;
    langSel.addEventListener('change', function () { drillState.language = langSel.value; drillState.drillId = ''; drillState.reply = ''; drillState.correction = null; drillState.gloss = ''; renderDrillState(); refreshDrillAttempts(); });
    l1.appendChild(langSel); row.appendChild(l1);
    var l2 = mk('label', 'zivo-field', 'Level');
    var lvlSel = document.createElement('select'); lvlSel.id = 'zivoDrillLevel'; lvlSel.className = 'zivo-select';
    [['beginner', 'Beginner'], ['intermediate', 'Intermediate'], ['advanced', 'Advanced']].forEach(function (x) { var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; lvlSel.appendChild(o); });
    lvlSel.value = drillState.level;
    lvlSel.addEventListener('change', function () { drillState.level = lvlSel.value; });
    l2.appendChild(lvlSel); row.appendChild(l2);
    var l3 = mk('label', 'zivo-field', 'Scenario');
    var scen = document.createElement('input'); scen.type = 'text'; scen.id = 'zivoDrillScenario'; scen.className = 'zivo-input'; scen.maxLength = 120; scen.value = drillState.scenario;
    scen.addEventListener('input', function () { drillState.scenario = scen.value; });
    l3.appendChild(scen); row.appendChild(l3);
    row.appendChild(mkBtn('Start drill', 'pg-btn is-sm is-primary', startDrill, { id: 'zivoDrillStartBtn' }));
    card.appendChild(row);
    var box = mk('div', 'zivo-card-box');
    box.id = 'zivoDrillReply';
    card.appendChild(box);
    card.appendChild(mk('p', 'zivo-muted', '')); // spacer for gloss styling
    var gloss = mk('p', 'zivo-muted'); gloss.id = 'zivoDrillGloss'; card.appendChild(gloss);
    var corr = mk('div', 'zivo-muted'); corr.id = 'zivoDrillCorrection'; card.appendChild(corr);
    var answerRow = mk('div', 'zivo-row');
    var inp = document.createElement('input'); inp.type = 'text'; inp.id = 'zivoDrillInput'; inp.className = 'zivo-input'; inp.placeholder = 'Type your reply'; inp.style.flex = '1 1 200px'; inp.maxLength = 1000;
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); var v = String(inp.value || '').trim(); if (v) submitDrill({ learner_text: v }); } });
    answerRow.appendChild(inp);
    answerRow.appendChild(mkBtn('Send', 'pg-btn is-sm is-primary', function () { var v = String(inp.value || '').trim(); if (!v) { toastMsg('Type your answer first.'); inp.focus(); return; } submitDrill({ learner_text: v }); }, { id: 'zivoDrillSendBtn' }));
    answerRow.appendChild(mkBtn('Answer by mic', 'pg-btn is-sm', toggleDrillMic, { id: 'zivoDrillMicBtn' }));
    answerRow.appendChild(mkBtn('Hear reply', 'pg-btn is-sm', function () { if (drillState.reply) speakTextViaTts(drillState.reply, { speed: 1, language: drillState.language }); }, { id: 'zivoDrillHearBtn' }));
    card.appendChild(answerRow);
    var status = mk('p', 'zivo-status-line'); status.id = 'zivoDrillStatus'; card.appendChild(status);
    var attempts = mk('div', ''); attempts.id = 'zivoDrillAttempts'; card.appendChild(attempts);
    renderDrillState();
    refreshDrillAttempts();
    return card;
  }

  function lessonLanguageLabel(lang) {
    var l = normalizeLang(lang);
    return l === 'es' ? 'Spanish' : l === 'hi' ? 'Hindi' : l === 'mr' ? 'Marathi' : 'English';
  }
  function lessonStatusLabel(lesson) {
    if (!lesson) return '';
    if (lesson.status === 'ready') return 'Ready · ' + Math.round(Number(lesson.duration_sec) || 0) + 's';
    if (lesson.status === 'failed') return 'Failed: ' + String(lesson.error || 'try again');
    return 'Generating ' + String(Number(lesson.progress) || 0) + '%';
  }
  function updateLessonCardDom() {
    var list = byId('zivoLessonList');
    if (!list) return;
    while (list.firstChild) list.removeChild(list.firstChild);
    if (!lessonState.lessons.length) {
      list.appendChild(mk('p', 'zivo-muted', 'No audio lessons yet. Paste text above to create one, or use Listen to sheet in Notes studio.'));
      return;
    }
    lessonState.lessons.slice(0, 12).forEach(function (lesson) {
      var row = mk('div', 'zivo-lesson-row');
      var main = mk('div', '');
      main.appendChild(mk('b', '', lesson.title || 'Audio lesson'));
      main.appendChild(mk('div', 'zivo-muted', lessonLanguageLabel(lesson.language) + ' · ' + lessonStatusLabel(lesson)));
      row.appendChild(main);
      var side = mk('div', 'zivo-row');
      if (lesson.status === 'ready') {
        side.appendChild(mkBtn('Play', 'pg-btn is-sm is-primary', function () { openLessonViewer(lesson); }, { ariaLabel: 'Play audio lesson ' + (lesson.title || '') }));
      }
      if (lesson.status === 'failed') {
        side.appendChild(mkBtn('Retry', 'pg-btn is-sm', function () { retryAudioLesson(lesson.id); }, { ariaLabel: 'Retry audio lesson ' + (lesson.title || '') }));
      }
      side.appendChild(mkBtn('Delete', 'pg-btn is-sm', function () { deleteAudioLesson(lesson.id); }, { ariaLabel: 'Delete audio lesson ' + (lesson.title || '') }));
      row.appendChild(side);
      list.appendChild(row);
    });
  }
  function refreshLessonList() {
    return apiJsonSafe('/api/audio_lessons?limit=12').then(function (res) {
      if (res && res.ok && res.data && Array.isArray(res.data.lessons)) {
        lessonState.lessons = res.data.lessons;
        updateLessonCardDom();
        lessonState.lessons.forEach(function (l) { if (l.status === 'generating') pollAudioLesson(l.id); });
      }
    }).catch(function () {});
  }
  function upsertLessonLocal(lesson) {
    if (!lesson || lesson.id == null) return;
    var idx = lessonState.lessons.findIndex(function (l) { return l.id === lesson.id; });
    if (idx >= 0) lessonState.lessons[idx] = lesson;
    else lessonState.lessons.unshift(lesson);
    updateLessonCardDom();
  }
  function pollAudioLesson(lessonId, opts) {
    opts = opts || {};
    if (!lessonId) return;
    if (lessonState.pollTimers[lessonId]) return;
    var tries = 0;
    function tick() {
      tries++;
      apiJsonSafe('/api/audio_lessons/' + encodeURIComponent(String(lessonId))).then(function (res) {
        if (!res || !res.ok || !res.data || !res.data.lesson) { lessonState.pollTimers[lessonId] = null; return; }
        var lesson = res.data.lesson;
        upsertLessonLocal(lesson);
        if (lessonState.current && lessonState.current.id === lesson.id) renderLessonViewer(lesson);
        if (typeof opts.onUpdate === 'function') opts.onUpdate(lesson);
        if (lesson.status === 'ready' || lesson.status === 'failed' || tries > 120) {
          lessonState.pollTimers[lessonId] = null;
          if (lesson.status === 'ready' && opts.autoOpen) openLessonViewer(lesson);
          return;
        }
        lessonState.pollTimers[lessonId] = setTimeout(tick, 1500);
      }).catch(function () {
        if (tries > 20) { lessonState.pollTimers[lessonId] = null; return; }
        lessonState.pollTimers[lessonId] = setTimeout(tick, 2000);
      });
    }
    lessonState.pollTimers[lessonId] = setTimeout(tick, 600);
  }
  function retryAudioLesson(lessonId) {
    apiJsonSafe('/api/audio_lessons/' + encodeURIComponent(String(lessonId)) + '/retry', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
      .then(function (res) {
        if (!res || !res.ok || !res.data || !res.data.ok) { toastMsg(apiErrText(res, 'Could not retry that lesson.')); return; }
        if (res.data.lesson) upsertLessonLocal(res.data.lesson);
        if (lessonState.current && lessonState.current.id === lessonId) renderLessonViewer(res.data.lesson);
        pollAudioLesson(lessonId);
      }).catch(function () { toastMsg('Could not retry that lesson.'); });
  }
  function deleteAudioLesson(lessonId) {
    apiJsonSafe('/api/audio_lessons/' + encodeURIComponent(String(lessonId)), { method: 'DELETE' })
      .then(function (res) {
        if (!res || !res.ok || !res.data || !res.data.ok) { toastMsg(apiErrText(res, 'Could not delete that lesson.')); return; }
        lessonState.lessons = lessonState.lessons.filter(function (l) { return l.id !== lessonId; });
        if (lessonState.pollTimers[lessonId]) { try { clearTimeout(lessonState.pollTimers[lessonId]); } catch (e) {} lessonState.pollTimers[lessonId] = null; }
        if (lessonState.current && lessonState.current.id === lessonId) closeLessonViewer();
        updateLessonCardDom();
      }).catch(function () { toastMsg('Could not delete that lesson.'); });
  }
  function createAudioLessonFromText(text, label, language) {
    var clean = String(text || '').trim();
    if (!clean) { toastMsg('Add some study text first.'); return Promise.resolve(null); }
    return apiJsonSafe('/api/audio_lessons', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_kind: 'text', text: clean, source_label: String(label || '').trim(), language: normalizeLang(language || 'en') }) })
      .then(function (res) {
        if (!res || !res.ok || !res.data || !res.data.ok) {
          var err = apiErrText(res, 'Could not create that audio lesson.');
          toastMsg(err);
          return { error: err };
        }
        var lesson = res.data.lesson || null;
        if (lesson) upsertLessonLocal(lesson);
        return { lesson: lesson };
      }).catch(function () { toastMsg('Could not create that audio lesson.'); return null; });
  }
  function buildLessonCard() {
    var card = mk('section', 'pg-card zivo-lab-card');
    card.id = 'zivoLessonCard';
    card.appendChild(mk('h2', 'pg-card-title', 'Audio lessons'));
    card.appendChild(mk('p', 'pg-card-sub', 'Turn pasted study text into a two-voice lesson with chapters, a transcript and exit questions.'));
    var ta = document.createElement('textarea');
    ta.id = 'zivoLessonText'; ta.className = 'zivo-textarea'; ta.rows = 4; ta.maxLength = 30000;
    ta.placeholder = 'Paste study material or lecture notes here';
    ta.setAttribute('aria-label', 'Study text for an audio lesson');
    card.appendChild(ta);
    var row = mk('div', 'zivo-row');
    var labelInp = document.createElement('input');
    labelInp.type = 'text'; labelInp.id = 'zivoLessonLabel'; labelInp.className = 'zivo-input'; labelInp.maxLength = 120; labelInp.placeholder = 'Lesson title (optional)';
    labelInp.style.flex = '1 1 180px';
    row.appendChild(labelInp);
    var langSel = document.createElement('select'); langSel.id = 'zivoLessonLang'; langSel.className = 'zivo-select';
    [['en', 'English'], ['es', 'Spanish'], ['hi', 'Hindi'], ['mr', 'Marathi']].forEach(function (x) { var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; langSel.appendChild(o); });
    row.appendChild(langSel);
    row.appendChild(mkBtn(lessonState.busy ? 'Creating...' : 'Create audio lesson', 'pg-btn is-sm is-primary', function () {
      if (lessonState.busy) return;
      var text = String(ta.value || '').trim();
      if (text.length < 12) { toastMsg('Paste a few sentences of study material first.'); ta.focus(); return; }
      lessonState.busy = true; lessonState.status = 'Building your lesson...';
      var btn = byId('zivoCreateLessonBtn');
      if (btn) btn.disabled = true;
      setText(byId('zivoLessonStatus'), lessonState.status);
      createAudioLessonFromText(text, labelInp.value, langSel.value).then(function (out) {
        lessonState.busy = false;
        if (btn) btn.disabled = false;
        if (out && out.lesson) {
          setText(byId('zivoLessonStatus'), 'Building "' + (out.lesson.title || 'Audio lesson') + '"...');
          ta.value = '';
          pollAudioLesson(out.lesson.id, { autoOpen: true });
        } else if (out && out.error) {
          setText(byId('zivoLessonStatus'), out.error);
        }
      });
    }, { id: 'zivoCreateLessonBtn' }));
    card.appendChild(row);
    var status = mk('p', 'zivo-status-line'); status.id = 'zivoLessonStatus'; card.appendChild(status);
    var list = mk('div', ''); list.id = 'zivoLessonList'; card.appendChild(list);
    updateLessonCardDom();
    refreshLessonList();
    return card;
  }

  // Lesson viewer modal.
  var lessonPlayer = { lesson: null, index: 0, audio: null, token: 0, playing: false };
  function stopLessonAudio() {
    lessonPlayer.token++;
    lessonPlayer.playing = false;
    try {
      if (lessonPlayer.audio) { lessonPlayer.audio.onended = null; lessonPlayer.audio.onerror = null; lessonPlayer.audio.pause(); lessonPlayer.audio.removeAttribute('src'); }
    } catch (e) {}
  }
  function lessonSegmentTitle(lesson, seg) {
    return String(seg.chapter_title || seg.speaker || 'Segment');
  }
  function renderLessonViewer(lesson) {
    var ov = byId('zivoLessonViewer');
    if (!ov) return;
    var panel = byId('zivoLessonViewerPanel');
    if (!panel) return;
    if (lesson) lessonState.current = lesson;
    var cur = lesson || lessonState.current;
    while (panel.firstChild) panel.removeChild(panel.firstChild);
    var head = mk('div', 'zivo-modal-head');
    var hleft = mk('div', '');
    hleft.appendChild(mk('div', 'review-kicker', 'Audio lesson'));
    hleft.appendChild(mk('h2', 'zivo-modal-title', (cur && cur.title) || 'Audio lesson'));
    hleft.appendChild(mk('p', 'zivo-modal-sub', (cur && cur.subtitle) || ''));
    head.appendChild(hleft);
    head.appendChild(mkBtn('Close', 'pg-btn is-sm', function () { closeLessonViewer(); }, { id: 'zivoLessonViewerClose', ariaLabel: 'Close audio lesson player' }));
    panel.appendChild(head);
    if (!cur) return;
    if (cur.status === 'generating') {
      var g = mk('div', 'zivo-card-box');
      g.appendChild(mk('p', '', 'Building your lesson audio. Progress: ' + String(Number(cur.progress) || 0) + '%'));
      panel.appendChild(g);
      pollAudioLesson(cur.id, { autoOpen: false });
      return;
    }
    if (cur.status === 'failed') {
      var f = mk('div', 'zivo-card-box');
      f.appendChild(mk('p', '', 'Audio synthesis failed: ' + String(cur.error || 'unknown error')));
      f.appendChild(mkBtn('Retry synthesis', 'pg-btn is-sm is-primary', function () { retryAudioLesson(cur.id); }, { id: 'zivoLessonRetryBtn' }));
      panel.appendChild(f);
      return;
    }
    var segs = Array.isArray(cur.segments) ? cur.segments : [];
    var chapters = Array.isArray(cur.chapters) ? cur.chapters : [];
    var controls = mk('div', 'zivo-row');
    var playBtn = mkBtn(lessonPlayer.playing ? 'Pause' : 'Play lesson', 'pg-btn is-sm is-primary', function () {
      if (!lessonPlayer.audio) lessonPlayer.audio = new Audio();
      applyPitchSafe(lessonPlayer.audio);
      if (lessonPlayer.playing) {
        try { lessonPlayer.audio.pause(); } catch (e) {}
        lessonPlayer.playing = false;
        playBtn.textContent = 'Play lesson';
        return;
      }
      if (lessonPlayer.audio && lessonPlayer.audio.src && !lessonPlayer.audio.ended) {
        try { var p = lessonPlayer.audio.play(); if (p && p.catch) p.catch(function () {}); } catch (e) {}
        lessonPlayer.playing = true; playBtn.textContent = 'Pause';
        return;
      }
      playLessonSegment(lessonPlayer.index || 0);
    }, { id: 'zivoLessonPlayBtn' });
    controls.appendChild(playBtn);
    controls.appendChild(mkBtn('Stop', 'pg-btn is-sm', function () {
      stopLessonAudio();
      var b = byId('zivoLessonPlayBtn'); if (b) b.textContent = 'Play lesson';
    }, { id: 'zivoLessonStopBtn' }));
    controls.appendChild(mk('span', 'zivo-muted', Math.round(Number(cur.duration_sec) || 0) + ' seconds'));
    panel.appendChild(controls);
    if (chapters.length) {
      var chRow = mk('div', 'zivo-chapter-row');
      chapters.forEach(function (ch) {
        chRow.appendChild(mkBtn(String(ch.title || ('Part ' + (Number(ch.index) + 1))) + ' · ' + formatClock(ch.start_sec || 0), 'zivo-chip', function () {
          playLessonSegment(Number(ch.first_segment) || 0);
        }, { ariaLabel: 'Jump to chapter ' + (ch.title || '') }));
      });
      panel.appendChild(chRow);
    }
    var transcriptBox = mk('div', '');
    transcriptBox.appendChild(mk('div', 'set-subhead', 'Transcript'));
    var list = mk('div', 'zivo-transcript-list');
    list.id = 'zivoLessonTranscript';
    segs.forEach(function (seg, idx) {
      var b = mk('button', 'zivo-transcript-row');
      b.type = 'button';
      b.dataset.lessonSeg = String(idx);
      b.textContent = (seg.speaker === 'host' ? 'Host' : 'Guest') + ': ' + String(seg.text || '');
      if (idx === Number(lessonPlayer.index || 0) && lessonPlayer.playing) b.setAttribute('aria-current', 'step');
      b.addEventListener('click', function () { playLessonSegment(idx); });
      list.appendChild(b);
    });
    transcriptBox.appendChild(list);
    panel.appendChild(transcriptBox);
    var qs = Array.isArray(cur.exit_questions) ? cur.exit_questions : [];
    if (qs.length) {
      panel.appendChild(mk('div', 'set-subhead', 'Exit questions'));
      qs.forEach(function (q) {
        var det = document.createElement('details');
        det.className = 'zivo-exit-q';
        det.appendChild(mk('summary', '', String(q.question || 'Question')));
        det.appendChild(mk('p', '', String(q.answer || '')));
        panel.appendChild(det);
      });
    }
    function playLessonSegment(idx) {
      if (!cur || !segs.length) return;
      idx = Math.max(0, Math.min(segs.length - 1, idx));
      var seg = segs[idx];
      if (!seg || !seg.audio_b64) { toastMsg('That lesson segment has no audio yet.'); return; }
      if (!lessonPlayer.audio) { lessonPlayer.audio = new Audio(); applyPitchSafe(lessonPlayer.audio); }
      stopLessonAudio();
      var token = lessonPlayer.token;
      lessonPlayer.lesson = cur;
      lessonPlayer.index = idx;
      lessonPlayer.playing = true;
      var au = lessonPlayer.audio;
      applyPitchSafe(au);
      au.onended = function () {
        if (token !== lessonPlayer.token) return;
        if (idx + 1 < segs.length) playLessonSegment(idx + 1);
        else { lessonPlayer.playing = false; var b = byId('zivoLessonPlayBtn'); if (b) b.textContent = 'Play lesson'; }
      };
      au.onerror = function () { lessonPlayer.playing = false; toastMsg('Audio playback failed.'); };
      au.src = 'data:audio/wav;base64,' + seg.audio_b64;
      try { au.currentTime = 0; } catch (e) {}
      var pb = byId('zivoLessonPlayBtn'); if (pb) pb.textContent = 'Pause';
      Array.prototype.forEach.call(panel.querySelectorAll('button[data-lesson-seg]'), function (b) {
        if (Number(b.dataset.lessonSeg) === idx) b.setAttribute('aria-current', 'step');
        else b.removeAttribute('aria-current');
      });
      var playP = au.play();
      if (playP && playP.catch) playP.catch(function () { toastMsg('Audio was blocked. Press Play lesson again.'); lessonPlayer.playing = false; });
    }
    lessonPlayer._playLessonSegment = playLessonSegment;
    lessonPlayer.lesson = cur;
    lessonPlayer.index = Math.max(0, Math.min(segs.length - 1, Number(lessonPlayer.index) || 0));
  }
  function openLessonViewer(lesson) {
    lessonState.current = lesson || null;
    var ov = byId('zivoLessonViewer');
    if (!ov) {
      ov = mk('div', 'zivo-modal-overlay');
      ov.id = 'zivoLessonViewer';
      ov.hidden = true;
      var panel = mk('div', 'zivo-modal-panel');
      panel.id = 'zivoLessonViewerPanel';
      panel.setAttribute('role', 'dialog');
      panel.setAttribute('aria-modal', 'true');
      panel.setAttribute('aria-label', 'Audio lesson player');
      panel.tabIndex = -1;
      ov.appendChild(panel);
      ov.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); closeLessonViewer(); } });
      ov.addEventListener('click', function (e) { if (e.target === ov) closeLessonViewer(); });
      document.body.appendChild(ov);
    }
    ov.hidden = false;
    try { document.body.classList.add('modal-open'); } catch (e) {}
    renderLessonViewer(lesson);
  }
  function closeLessonViewer() {
    stopLessonAudio();
    lessonPlayer.playing = false;
    var ov = byId('zivoLessonViewer');
    if (ov) ov.hidden = true;
    lessonState.current = null;
    try { if (!byId('spokenReviewOverlay') || byId('spokenReviewOverlay').hidden) document.body.classList.remove('modal-open'); } catch (e) {}
  }

  function enhanceNotesPage() {
    if (!document.body || document.body.dataset.page !== 'notes') return;
    var copyBtn = byId('nsCopyBtn');
    if (!copyBtn) return;
    if (!byId('zivoListenSheetBtn')) {
      var b = mkBtn('Listen to sheet', 'pg-btn is-sm', function () {
        var cur = null, text = '';
        try {
          if (window.ZivoNotes && typeof window.ZivoNotes.state === 'function') cur = window.ZivoNotes.state().current || null;
          if (window.ZivoNotes && typeof window.ZivoNotes.copyText === 'function') text = String(window.ZivoNotes.copyText() || '');
        } catch (e) {}
        if (!text.trim()) { toastMsg('Open or generate a notes sheet first.'); return; }
        var status = byId('zivoListenSheetStatus');
        setText(status, 'Building audio lesson...');
        b.disabled = true;
        var payload = { source_kind: cur && cur.id ? 'notes' : 'text', text: text, source_label: (cur && cur.title) || 'Notes sheet', language: 'en' };
        if (cur && cur.id) payload.source_ref = cur.id;
        apiJsonSafe('/api/audio_lessons', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
          .then(function (res) {
            b.disabled = false;
            if (!res || !res.ok || !res.data || !res.data.ok) {
              var err = apiErrText(res, 'Could not build an audio lesson.');
              setText(status, err);
              toastMsg(err);
              return;
            }
            var lesson = res.data.lesson || null;
            if (lesson) {
              upsertLessonLocal(lesson);
              setText(status, 'Building "' + (lesson.title || 'Audio lesson') + '"...');
              pollAudioLesson(lesson.id, { autoOpen: false, onUpdate: function (l) {
                setText(status, lessonStatusLabel(l));
                if (l.status === 'ready' && document.body && document.body.dataset.page === 'notes') openLessonViewer(l);
              } });
            }
          }).catch(function () { b.disabled = false; setText(status, 'Could not build an audio lesson.'); toastMsg('Could not build an audio lesson.'); });
      }, { id: 'zivoListenSheetBtn', ariaLabel: 'Turn this notes sheet into an audio lesson', title: 'Turn this notes sheet into a spoken audio lesson' });
      if (copyBtn.parentNode) copyBtn.parentNode.insertBefore(b, copyBtn.nextSibling);
      var st = mk('span', 'zivo-status-line');
      st.id = 'zivoListenSheetStatus';
      if (copyBtn.parentNode) copyBtn.parentNode.appendChild(st);
    }
  }

  // ── Recap follow-up buttons ──────────────────────────────────────────────
  function recapTextFromObject(rec) {
    if (!rec) return '';
    var bits = [];
    if (rec.summary) bits.push(String(rec.summary));
    var addList = function (label, arr) {
      if (!Array.isArray(arr) || !arr.length) return;
      var vals = arr.map(function (x) {
        if (x && typeof x === 'object') return String(x.front || '') + ': ' + String(x.back || '');
        return String(x || '');
      }).filter(function (s) { return !!s.trim(); });
      if (vals.length) bits.push(label + ': ' + vals.join('. ') + '.');
    };
    addList('Decisions', rec.decisions);
    addList('Loose ends', rec.loose_ends);
    addList('Cards', rec.cards);
    addList('Notes', rec.notes);
    return bits.join(' ').trim() || String(rec.transcript || rec.title || '');
  }
  function addRecapButtons(host, rec, compact) {
    if (!host || !rec || rec.id == null) return;
    var rid = String(rec.id);
    var marker = host.querySelector ? host.querySelector('[data-zivo-recap-actions="' + rid + '"]') : null;
    if (marker) return;
    var existing = host.querySelectorAll ? host.querySelectorAll('.zivo-recap-actions') : [];
    Array.prototype.forEach.call(existing, function (n) { if (n.parentNode) n.parentNode.removeChild(n); });
    var row = mk('div', 'zivo-recap-actions');
    row.dataset.zivoRecapActions = rid;
    var addBtn = mkBtn('Add cards to review', 'pg-btn is-sm', function () {
      addBtn.disabled = true;
      apiJsonSafe('/api/recap/' + encodeURIComponent(rid) + '/cards', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (res) {
          addBtn.disabled = false;
          if (!res || !res.ok || !res.data || !res.data.ok) { toastMsg(apiErrText(res, 'Could not add those cards.')); return; }
          var added = Number(res.data.added) || 0, skipped = Number(res.data.skipped) || 0;
          toastMsg('Added ' + added + ' card' + (added === 1 ? '' : 's') + ' to review' + (skipped ? ' (' + skipped + ' already saved)' : '') + '.');
          addBtn.textContent = added > 0 ? ('Added ' + added) : 'Already saved';
          try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e) {}
        }).catch(function () { addBtn.disabled = false; toastMsg('Could not add those cards.'); });
    }, { ariaLabel: 'Add recap cards to the review queue' });
    var listenBtn = mkBtn('Listen to recap', 'pg-btn is-sm', function () {
      apiJsonSafe('/api/recap/' + encodeURIComponent(rid) + '/audio').then(function (res) {
        var text = (res && res.ok && res.data && res.data.text) ? String(res.data.text) : recapTextFromObject(rec);
        var title = (res && res.ok && res.data && res.data.title) ? String(res.data.title) : String(rec.title || 'Session recap');
        if (!text.trim()) { toastMsg('There is no recap text to read yet.'); return; }
        if (window.ZivoListen && typeof window.ZivoListen.playReply === 'function') {
          window.ZivoListen.playReply({ text: text, title: 'Recap: ' + title });
        } else {
          speakTextViaTts(text, { speed: 1 });
        }
      }).catch(function () {
        var fallback = recapTextFromObject(rec);
        if (fallback && window.ZivoListen) window.ZivoListen.playReply({ text: fallback, title: 'Recap: ' + String(rec.title || '') });
      });
    }, { ariaLabel: 'Listen to the recap summary' });
    row.appendChild(addBtn);
    row.appendChild(listenBtn);
    if (compact) {
      host.appendChild(row);
    } else {
      var titleNode = host.querySelector ? host.querySelector('b') : null;
      if (titleNode && titleNode.parentNode === host) host.insertBefore(row, titleNode.nextSibling);
      else host.appendChild(row);
    }
  }
  function enhanceRecapButtons() {
    if (!document.body || document.body.dataset.page !== 'speaking') return;
    var ta = byId('recapText');
    if (!ta) return;
    var card = ta.closest ? ta.closest('.pg-card') : null;
    if (!card) return;
    var st = getVoiceLabState();
    if (!st) return;
    var rec = st.recapResult || null;
    var boxes = card.querySelectorAll('.reading-result');
    if (rec && boxes.length) {
      addRecapButtons(boxes[0], rec, false);
    }
    var recaps = Array.isArray(st.recaps) ? st.recaps.slice(0, 6) : [];
    var rows = card.querySelectorAll('.pr-row');
    if (recaps.length && rows.length) {
      Array.prototype.forEach.call(rows, function (row, idx) {
        var r = recaps[idx];
        if (!r || r.id == null) return;
        var titleNode = row.querySelector('b');
        var titleTxt = titleNode ? String(titleNode.textContent || '') : '';
        if (titleTxt && r.title && titleTxt !== String(r.title)) {
          var found = recaps.find(function (x) { return String(x.title || '') === titleTxt; });
          if (found) r = found;
        }
        var side = row.querySelector('.pr-row-side');
        if (side) addRecapButtons(side, r, true);
      });
    }
  }

  // ── Spoken review overlay ───────────────────────────────────────────────
  var srState = {
    reviewId: null, phase: 'front', index: 0, count: 0, total: 0, item: null, source: 'flashcards',
    busy: false, pendingGrade: null, pendingConfirm: null, lastFocus: null, audio: null,
    recognition: null, listening: false, message: 'Press Start review to begin.', done: false,
    speechSeq: 0
  };
  function srPanelOpen() {
    var ov = byId('spokenReviewOverlay');
    return !!(ov && !ov.hidden);
  }
  function stopSrSpeech() {
    srState.speechSeq = (Number(srState.speechSeq) || 0) + 1;
    try {
      if (srState.audio) {
        srState.audio.onended = null;
        srState.audio.onerror = null;
        srState.audio.pause();
        srState.audio.removeAttribute('src');
      }
    } catch (e) {}
    srState.audio = null;
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
  }
  function stopSrRecognition() {
    try { if (srState.recognition) { srState.recognition.onresult = null; srState.recognition.onend = null; srState.recognition.onerror = null; srState.recognition.stop(); } } catch (e) {}
    srState.recognition = null;
    srState.listening = false;
  }
  function srSpeak(text) {
    var clean = String(text || '').trim();
    if (!clean) return;
    stopSrSpeech();
    var seq = Number(srState.speechSeq) || 0;
    apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: clean.slice(0, 6000), speed: 1 }) })
      .then(function (res) {
        if (seq !== srState.speechSeq || !srPanelOpen()) return;
        if (res && res.ok && res.data && res.data.audio_b64) {
          try {
            var audio = new Audio('data:audio/wav;base64,' + res.data.audio_b64);
            srState.audio = audio;
            applyPitchSafe(audio);
            var p = audio.play();
            if (p && p.catch) p.catch(function () {
              if (seq !== srState.speechSeq) return;
              if (srState.audio === audio) srState.audio = null;
              if (srPanelOpen()) speakWithBrowser(clean, 'en');
            });
          } catch (e) {
            if (seq === srState.speechSeq) speakWithBrowser(clean, 'en');
          }
        } else {
          speakWithBrowser(clean, 'en');
        }
      }).catch(function () {
        if (seq === srState.speechSeq && srPanelOpen()) speakWithBrowser(clean, 'en');
      });
  }
  function srEnsureOverlay() {
    if (byId('spokenReviewOverlay')) return;
    var ov = mk('div', 'zivo-modal-overlay');
    ov.id = 'spokenReviewOverlay';
    ov.hidden = true;
    var panel = mk('div', 'zivo-modal-panel');
    panel.id = 'spokenReviewPanel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'spokenReviewTitle');
    panel.tabIndex = -1;
    ov.appendChild(panel);
    var head = mk('div', 'zivo-modal-head');
    var hleft = mk('div', '');
    hleft.appendChild(mk('div', 'review-kicker', 'Speaking practice'));
    var title = mk('h2', 'zivo-modal-title', 'Spoken review'); title.id = 'spokenReviewTitle';
    hleft.appendChild(title);
    hleft.appendChild(mk('p', 'zivo-modal-sub', 'Listen to the front, say show or reveal, then say again, hard, good or easy and confirm.'));
    head.appendChild(hleft);
    head.appendChild(mkBtn('Close', 'pg-btn is-sm', function () { closeSpokenReviewOverlay(true); }, { id: 'spokenReviewCloseBtn', ariaLabel: 'Close spoken review' }));
    panel.appendChild(head);
    var controls = mk('div', 'zivo-row');
    var sLabel = mk('label', 'zivo-field', 'Source');
    var sSel = document.createElement('select'); sSel.id = 'spokenReviewSource'; sSel.className = 'zivo-select';
    [['flashcards', 'Flashcards'], ['vocab', 'Vocabulary'], ['mixed', 'Mixed']].forEach(function (x) { var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; sSel.appendChild(o); });
    sLabel.appendChild(sSel); controls.appendChild(sLabel);
    controls.appendChild(mkBtn('Start review', 'pg-btn is-sm is-primary', startSpokenReview, { id: 'spokenReviewStartBtn' }));
    var progress = mk('span', 'zivo-muted'); progress.id = 'spokenReviewProgress'; controls.appendChild(progress);
    panel.appendChild(controls);
    var msg = mk('p', 'zivo-muted'); msg.id = 'spokenReviewMessage'; panel.appendChild(msg);
    var card = mk('div', 'zivo-card-box'); card.id = 'spokenReviewCard';
    card.appendChild(mk('div', 'zivo-muted', 'Front'));
    var front = mk('div', 'zivo-big-text'); front.id = 'spokenReviewFront'; card.appendChild(front);
    var frontActs = mk('div', 'zivo-row');
    frontActs.appendChild(mkBtn('Show answer', 'pg-btn is-sm is-primary', function () { srSendAction({ action: 'show' }); }, { id: 'spokenReviewShowBtn' }));
    frontActs.appendChild(mkBtn('Repeat', 'pg-btn is-sm', function () { srSendAction({ action: 'repeat' }); }, { id: 'spokenReviewRepeatBtn' }));
    frontActs.appendChild(mkBtn('Stop', 'pg-btn is-sm', function () { closeSpokenReviewOverlay(true); }, { id: 'spokenReviewStopBtn' }));
    card.appendChild(frontActs);
    var backWrap = mk('div', ''); backWrap.id = 'spokenReviewBackWrap'; backWrap.hidden = true;
    backWrap.appendChild(mk('div', 'zivo-muted', 'Answer'));
    var back = mk('div', 'zivo-big-text'); back.id = 'spokenReviewBack'; backWrap.appendChild(back);
    card.appendChild(backWrap);
    var confirmBox = mk('div', 'zivo-card-box'); confirmBox.id = 'spokenReviewConfirmBox'; confirmBox.hidden = true;
    var confirmText = mk('p', ''); confirmText.id = 'spokenReviewConfirmText'; confirmBox.appendChild(confirmText);
    var confirmActs = mk('div', 'zivo-row');
    confirmActs.appendChild(mkBtn('Confirm', 'pg-btn is-sm zivo-btn-primary', function () {
      if (!srState.pendingConfirm || srState.busy) return;
      var g = srState.pendingConfirm;
      srState.pendingConfirm = null;
      srSendAction({ action: g, confirm: true });
    }, { id: 'spokenReviewConfirmBtn' }));
    confirmActs.appendChild(mkBtn('Cancel', 'pg-btn is-sm', function () { srState.pendingConfirm = null; srState.pendingGrade = null; renderSpokenReview(); }, { id: 'spokenReviewCancelBtn' }));
    confirmBox.appendChild(confirmActs);
    card.appendChild(confirmBox);
    var grades = mk('div', 'zivo-grade-row'); grades.id = 'spokenReviewGrades';
    [['again', 'Again'], ['hard', 'Hard'], ['good', 'Good'], ['easy', 'Easy']].forEach(function (g) {
      grades.appendChild(mkBtn(g[1], 'zivo-grade-btn', function () {
        if (srState.phase !== 'back' || srState.busy) return;
        srState.pendingConfirm = g[0];
        srState.pendingGrade = g[0];
        renderSpokenReview();
        var c = byId('spokenReviewConfirmBtn'); if (c) { try { c.focus(); } catch (e) {} }
      }, { id: 'spokenReviewGrade-' + g[0], ariaLabel: 'Rate ' + g[1] + ' and confirm' }));
    });
    card.appendChild(grades);
    panel.appendChild(card);
    var inputRow = mk('div', 'zivo-row'); inputRow.style.marginTop = '10px';
    var inp = document.createElement('input'); inp.type = 'text'; inp.id = 'spokenReviewInput'; inp.className = 'zivo-input'; inp.style.flex = '1 1 200px';
    inp.placeholder = 'Say or type show, repeat, good, confirm'; inp.maxLength = 500;
    inp.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); srSubmitTyped(); } });
    inputRow.appendChild(inp);
    inputRow.appendChild(mkBtn('Send', 'pg-btn is-sm is-primary', srSubmitTyped, { id: 'spokenReviewSendBtn' }));
    inputRow.appendChild(mkBtn('Listen', 'pg-btn is-sm', srToggleListen, { id: 'spokenReviewMicBtn' }));
    panel.appendChild(inputRow);
    var heard = mk('p', 'zivo-muted'); heard.id = 'spokenReviewHeard'; panel.appendChild(heard);
    ov.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeSpokenReviewOverlay(true); return; }
      if (e.key === 'Tab') srTrapTab(e);
    });
    ov.addEventListener('pointerdown', function (e) { if (e.target === ov) closeSpokenReviewOverlay(true); });
    document.body.appendChild(ov);
  }
  function srFocusables() {
    var ov = byId('spokenReviewOverlay');
    if (!ov) return [];
    return Array.prototype.slice.call(ov.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex]:not([tabindex="-1"])'))
      .filter(function (el) { return !el.hidden && el.getClientRects().length > 0; });
  }
  function srTrapTab(e) {
    var items = srFocusables();
    if (!items.length) return;
    var idx = items.indexOf(document.activeElement);
    if (e.shiftKey) {
      if (idx <= 0) { e.preventDefault(); try { items[items.length - 1].focus(); } catch (err) {} }
    } else if (idx === -1 || idx === items.length - 1) {
      e.preventDefault(); try { items[0].focus(); } catch (err) {}
    }
  }
  function renderSpokenReview() {
    var progress = byId('spokenReviewProgress');
    if (srState.count > 0 && !srState.done) setText(progress, (srState.index + 1) + ' of ' + srState.count);
    else if (srState.done) setText(progress, 'Complete');
    else setText(progress, '');
    var msg = byId('spokenReviewMessage');
    setText(msg, srState.message || '');
    var item = srState.item || {};
    setText(byId('spokenReviewFront'), item.front || item.term || (srState.done ? 'Review complete.' : ''));
    var backWrap = byId('spokenReviewBackWrap');
    if (backWrap) backWrap.hidden = !(srState.phase === 'back' && item && (item.back || item.meaning));
    setText(byId('spokenReviewBack'), item.back || item.meaning || '');
    var confirmBox = byId('spokenReviewConfirmBox');
    if (confirmBox) {
      confirmBox.hidden = !srState.pendingConfirm;
      if (srState.pendingConfirm) setText(byId('spokenReviewConfirmText'), 'Save rating: ' + srState.pendingConfirm + '?');
    }
    var gradeIds = ['again', 'hard', 'good', 'easy'];
    gradeIds.forEach(function (g) {
      var b = byId('spokenReviewGrade-' + g);
      if (b) b.disabled = srState.busy || srState.phase !== 'back' || srState.done;
    });
    ['spokenReviewShowBtn', 'spokenReviewRepeatBtn'].forEach(function (id) {
      var b = byId(id);
      if (b) b.disabled = srState.busy || !srState.reviewId || srState.done;
    });
    var startBtn = byId('spokenReviewStartBtn');
    if (startBtn) startBtn.disabled = srState.busy;
    var sendBtn = byId('spokenReviewSendBtn');
    if (sendBtn) sendBtn.disabled = srState.busy || !srState.reviewId;
    var micBtn = byId('spokenReviewMicBtn');
    if (micBtn) { micBtn.textContent = srState.listening ? 'Stop listening' : 'Listen'; micBtn.disabled = srState.busy || !srState.reviewId; }
    var card = byId('spokenReviewCard');
    if (card) card.hidden = !srState.reviewId;
  }
  function openSpokenReviewOverlay() {
    srEnsureOverlay();
    var ov = byId('spokenReviewOverlay');
    if (!ov) return;
    srState.lastFocus = (document.activeElement && document.activeElement.focus) ? document.activeElement : null;
    ov.hidden = false;
    try { document.body.classList.add('modal-open'); } catch (e) {}
    renderSpokenReview();
    try { var s = byId('spokenReviewSource'); if (s) s.focus({ preventScroll: true }); } catch (e) {}
  }
  function closeSpokenReviewOverlay(refocus) {
    stopSrSpeech();
    stopSrRecognition();
    if (srState.reviewId && srState.phase !== 'done' && !srState.done) {
      try {
        fetch('/api/voice_review/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ review_id: srState.reviewId, phase: srState.phase, action: 'stop' }), keepalive: true }).catch(function () {});
      } catch (e) {}
    }
    var ov = byId('spokenReviewOverlay');
    if (ov) ov.hidden = true;
    try {
      if (!byId('zivoLessonViewer') || byId('zivoLessonViewer').hidden) document.body.classList.remove('modal-open');
    } catch (e) {}
    srState.reviewId = null; srState.item = null; srState.done = false; srState.phase = 'front'; srState.index = 0; srState.count = 0;
    srState.pendingGrade = null; srState.pendingConfirm = null; srState.busy = false; srState.message = 'Press Start review to begin.';
    var heard = byId('spokenReviewHeard'); if (heard) heard.textContent = '';
    renderSpokenReview();
    if (refocus !== false && srState.lastFocus && document.contains(srState.lastFocus)) {
      try { srState.lastFocus.focus({ preventScroll: true }); } catch (e) {}
    }
    srState.lastFocus = null;
  }
  function startSpokenReview() {
    if (srState.busy) return;
    var sel = byId('spokenReviewSource');
    var source = sel ? sel.value : 'flashcards';
    srState.busy = true;
    srState.message = 'Loading cards...';
    srState.done = false;
    renderSpokenReview();
    apiJsonSafe('/api/voice_review/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source: source, limit: 10 }) })
      .then(function (res) {
        srState.busy = false;
        if (!res || !res.ok || !res.data || !res.data.ok) {
          srState.message = apiErrText(res, 'Could not start spoken review.');
          renderSpokenReview(); return;
        }
        var d = res.data;
        if (d.empty || !d.review_id) {
          srState.reviewId = null; srState.item = null; srState.count = 0; srState.done = true;
          srState.message = d.say || 'No cards are due right now.';
          renderSpokenReview(); return;
        }
        srState.reviewId = d.review_id;
        srState.phase = d.phase || 'front';
        srState.index = Number(d.index) || 0;
        srState.count = Number(d.count || d.total) || 0;
        srState.item = d.item || null;
        srState.pendingGrade = null; srState.pendingConfirm = null;
        srState.message = 'Listen, then say show or reveal when you are ready.';
        renderSpokenReview();
        srSpeak((srState.item && (srState.item.front || srState.item.term)) || d.say || '');
      }).catch(function () { srState.busy = false; srState.message = 'Could not start spoken review.'; renderSpokenReview(); });
  }
  function srApplyResponse(data) {
    if (!data || typeof data !== 'object') return;
    if (data.stopped) { closeSpokenReviewOverlay(true); return; }
    if (data.needs_confirmation) {
      srState.pendingGrade = data.pending_grade || data.grade || '';
      srState.pendingConfirm = srState.pendingGrade;
      srState.message = data.say || ('Say confirm to save ' + srState.pendingGrade + '.');
      renderSpokenReview();
      srSpeak(srState.message);
      return;
    }
    if (data.recognized === false) {
      srState.message = data.say || 'I did not catch that. Try again.';
      renderSpokenReview();
      srSpeak(srState.message);
      return;
    }
    if (data.committed) {
      srState.phase = data.phase || (data.done ? 'done' : 'front');
      srState.index = Number(data.index) || 0;
      srState.count = Number(data.count || data.total) || srState.count;
      srState.item = data.done ? null : (data.item || null);
      srState.done = !!data.done;
      srState.pendingGrade = null; srState.pendingConfirm = null;
      srState.message = data.done ? 'Review complete.' : 'Card saved. Here is the next front.';
      renderSpokenReview();
      if (data.done) {
        srSpeak('Review complete.');
        try { if (typeof refreshReviewBadge === 'function') refreshReviewBadge(); } catch (e) {}
      } else {
        srSpeak((srState.item && (srState.item.front || srState.item.term)) || data.say || '');
      }
      return;
    }
    if (data.intent === 'show') {
      srState.phase = 'back';
      srState.pendingGrade = null; srState.pendingConfirm = null;
      if (data.item) srState.item = data.item;
      if (srState.item && data.back) srState.item.back = data.back;
      srState.message = 'Say again, hard, good, easy, repeat, stop, or confirm.';
      renderSpokenReview();
      srSpeak(data.say || (srState.item && srState.item.back) || '');
      return;
    }
    if (data.intent === 'repeat') {
      srState.message = 'Repeating.';
      renderSpokenReview();
      srSpeak(data.say || '');
      return;
    }
    srState.message = data.say || 'Done.';
    renderSpokenReview();
  }
  function srSendAction(payload) {
    if (!srState.reviewId || srState.busy) return;
    if (srState.phase === 'done' || srState.done) return;
    srState.busy = true;
    renderSpokenReview();
    var body = Object.assign({ review_id: srState.reviewId, phase: srState.phase, elapsed_ms: 0 }, payload || {});
    apiJsonSafe('/api/voice_review/answer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function (res) {
        srState.busy = false;
        if (!res || !res.ok || !res.data || !res.data.ok) {
          if (res && res.status === 404) {
            srState.reviewId = null; srState.done = true;
            srState.message = 'This spoken review expired. Press Start review to begin again.';
            renderSpokenReview(); return;
          }
          srState.message = apiErrText(res, 'Could not process that.');
          renderSpokenReview(); return;
        }
        srApplyResponse(res.data);
      }).catch(function () { srState.busy = false; srState.message = 'Could not process that.'; renderSpokenReview(); });
  }
  function srSubmitTyped() {
    var inp = byId('spokenReviewInput');
    var text = String(inp ? inp.value : '').trim();
    if (!text) return;
    if (inp) inp.value = '';
    var heard = byId('spokenReviewHeard');
    setText(heard, 'You said: ' + text);
    srSendAction({ transcript: text });
  }
  function srToggleListen() {
    if (srState.listening) { stopSrRecognition(); renderSpokenReview(); return; }
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      srState.message = 'Live speech recognition is not available in this browser. Type your answer below.';
      renderSpokenReview();
      var inp = byId('spokenReviewInput'); if (inp) inp.focus();
      return;
    }
    try {
      var rec = new SR();
      srState.recognition = rec;
      srState.listening = true;
      rec.lang = 'en-US';
      rec.interimResults = true;
      rec.continuous = false;
      rec.onresult = function (ev) {
        var txt = '';
        for (var i = 0; i < ev.results.length; i++) txt += ' ' + (ev.results[i][0] ? ev.results[i][0].transcript : '');
        txt = txt.replace(/\s+/g, ' ').trim();
        setText(byId('spokenReviewHeard'), 'Heard: ' + txt);
        var last = ev.results[ev.results.length - 1];
        if (last && last.isFinal && txt) {
          stopSrRecognition();
          renderSpokenReview();
          if (txt) srSendAction({ transcript: txt });
        }
      };
      rec.onerror = function () { srState.listening = false; srState.message = 'Could not hear that. Type your answer instead.'; renderSpokenReview(); };
      rec.onend = function () { if (srState.listening) { srState.listening = false; renderSpokenReview(); } };
      rec.start();
      srState.message = 'Listening... say show, repeat, a grade, or confirm.';
      renderSpokenReview();
    } catch (e) {
      srState.listening = false;
      srState.message = 'Speech recognition could not start. Type your answer instead.';
      renderSpokenReview();
    }
  }

  // ── Settings voice samples and mic check ───────────────────────────────
  var voiceSampleBusy = false;
  function currentVoiceLanguageSafe() {
    try { if (typeof currentVoiceLanguage === 'function') return currentVoiceLanguage(); } catch (e) {}
    var lp = null; try { if (typeof learnerProfile !== 'undefined') lp = learnerProfile; } catch (e) {}
    var sel = byId('settingVoiceLanguage');
    var raw = String((sel && sel.value) || (lp && (lp.voice_language || (lp.prefs && lp.prefs.voice_language))) || 'en').toLowerCase();
    return normalizeLang(raw);
  }
  function currentSpokenVoiceSafe() {
    try { if (typeof currentSpokenVoice === 'function') { var v = currentSpokenVoice(currentVoiceLanguageSafe()); if (v) return v; } } catch (e) {}
    var chosen = document.querySelector('#setVoiceRow [data-voice-choice][aria-pressed="true"]');
    return chosen ? String(chosen.dataset.voiceChoice || 'Mia') : 'Mia';
  }
  var SAMPLE_TEXT = {
    en: 'Hello, this is how I sound when I read your study notes.',
    es: 'Hola, así suena mi voz al leer tus apuntes.',
    hi: 'नमस्ते, मैं आपके नोट्स पढ़ती हूँ।',
    mr: 'नमस्ते, मी तुमच्या नोट्स वाचते.'
  };
  function playVoiceSample(voiceId, lang) {
    var language = normalizeLang(lang || currentVoiceLanguageSafe());
    var text = SAMPLE_TEXT[language] || SAMPLE_TEXT.en;
    var voice = String(voiceId || '').trim();
    if (!voice) voice = currentSpokenVoiceSafe();
    return apiJsonSafe('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: text, voice: voice, language: language, speed: 1 }) }).then(function (res) {
      if (res && res.ok && res.data && res.data.audio_b64) {
        if (res.data.voice_fallback && language === 'es') toastMsg('Spanish uses the English fallback voice for now.');
        return playAudioB64(res.data.audio_b64, { speed: 1 });
      }
      toastMsg('Voice sample is unavailable right now.');
      return false;
    }).catch(function () { toastMsg('Voice sample is unavailable right now.'); return false; });
  }
  function enhanceSettingsVoices() {
    if (!document.body || document.body.dataset.page !== 'settings') return;
    var row = byId('setVoiceRow');
    if (!row) return;
    var choices = row.querySelectorAll('[data-voice-choice]');
    Array.prototype.forEach.call(choices, function (choice) {
      var id = String(choice.dataset.voiceChoice || '');
      if (!id) return;
      if (choice.dataset.zivoSampleAdded === id && choice.nextSibling && choice.nextSibling.dataset && choice.nextSibling.dataset.voiceSample === id) return;
      var existing = row.querySelector('[data-voice-sample="' + id + '"]');
      if (existing) return;
      var label = String(choice.getAttribute('aria-label') || id).split(' ')[0];
      var sample = mkBtn('Hear ' + label, 'pg-btn is-sm zivo-voice-sample', function (e) {
        if (e && e.stopPropagation) e.stopPropagation();
        if (voiceSampleBusy) return;
        voiceSampleBusy = true;
        var status = byId('zivoVoiceSampleStatus');
        setText(status, 'Playing ' + label + '...');
        playVoiceSample(id, currentVoiceLanguageSafe()).then(function (ok) {
          voiceSampleBusy = false;
          setText(status, ok ? 'Sample finished.' : 'Voice sample failed. Check voice settings or network.');
        });
      }, { ariaLabel: 'Hear a sample of voice ' + label, title: 'Play a short sample with this voice' });
      sample.dataset.voiceSample = id;
      choice.dataset.zivoSampleAdded = id;
      if (choice.parentNode === row) row.insertBefore(sample, choice.nextSibling);
      else row.appendChild(sample);
    });
    var voiceCard = row.closest ? row.closest('.pg-card') : null;
    if (voiceCard && !byId('zivoVoiceCheckBtn')) {
      var line = mk('div', 'set-voice-line');
      var checkBtn = mkBtn('Check voice and mic', 'pg-btn is-sm', function () {
        var status = byId('zivoVoiceSampleStatus');
        var voice = currentSpokenVoiceSafe();
        var lang = currentVoiceLanguageSafe();
        setText(status, 'Playing voice sample...');
        playVoiceSample(voice, lang).then(function (ok) {
          if (!ok) {
            setText(status, 'Voice sample failed. Check voice settings or network.');
            return;
          }
          setText(status, 'Voice checked. Checking microphone...');
          if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
            setText(status, 'Voice checked. Microphone is not available in this browser.');
            return;
          }
          navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
            try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
            setText(status, 'Voice and microphone work on this device.');
          }).catch(function () { setText(status, 'Voice works. Microphone permission was denied or no device was found.'); });
        });
      }, { id: 'zivoVoiceCheckBtn', ariaLabel: 'Play a voice sample and check the microphone' });
      var statusSpan = mk('span', 'zivo-status-line');
      statusSpan.id = 'zivoVoiceSampleStatus';
      line.appendChild(checkBtn);
      line.appendChild(statusSpan);
      var anchor = byId('setVoiceNow');
      if (anchor && anchor.parentNode === voiceCard) voiceCard.insertBefore(line, anchor.nextSibling);
      else voiceCard.appendChild(line);
    }
  }

  // ── Speaking lab extra cards and entry buttons ───────────────────────────
  function enhanceSpeakingLab() {
    if (!document.body || document.body.dataset.page !== 'speaking') return;
    var extras = byId('voiceLabExtras');
    if (!extras) return;
    enhanceReadingCard();
    var grid = extras.querySelector('.sp-grid') || extras;
    if (!byId('zivoSpeakingExtra')) {
      var wrap = mk('div', 'ui-stack');
      wrap.id = 'zivoSpeakingExtra';
      wrap.style.gridColumn = '1 / -1';
      var srCard = mk('section', 'pg-card zivo-lab-card');
      srCard.id = 'zivoSpokenReviewCard';
      srCard.appendChild(mk('h2', 'pg-card-title', 'Spoken review'));
      srCard.appendChild(mk('p', 'pg-card-sub', 'Review due flashcards or saved vocabulary by voice in a flat focus overlay. Spoken grades ask for confirmation before saving.'));
      srCard.appendChild(mkBtn('Spoken review', 'pg-btn is-sm is-primary', function () { openSpokenReviewOverlay(); }, { id: 'zivoSpokenReviewStartBtn', ariaLabel: 'Open spoken review overlay' }));
      wrap.appendChild(srCard);
      wrap.appendChild(buildDrillCard());
      wrap.appendChild(buildLessonCard());
      if (grid.classList && grid.classList.contains('sp-grid')) grid.appendChild(wrap);
      else extras.appendChild(wrap);
    } else {
      enhanceRecapButtons();
    }
  }
  function enhanceReviewAndVocabButtons() {
    var reviewTabs = document.querySelector('#reviewOverlay .review-tabs');
    if (reviewTabs && !byId('zivoSpokenReviewOpenBtn')) {
      var b = mkBtn('Spoken review', 'pg-btn is-sm zivo-spoken-open', function () { openSpokenReviewOverlay(); }, { id: 'zivoSpokenReviewOpenBtn', ariaLabel: 'Open spoken review overlay' });
      b.setAttribute('aria-haspopup', 'dialog');
      var counts = byId('reviewCounts');
      if (counts && counts.parentNode === reviewTabs) reviewTabs.insertBefore(b, counts);
      else reviewTabs.appendChild(b);
    }
    if (document.body && document.body.dataset.page === 'vocabulary') {
      var page = byId('pageVocabulary');
      if (page && !byId('zivoVocabSpokenReviewBtn')) {
        var actions = page.querySelector('.page-head .page-actions');
        if (actions) {
          actions.appendChild(mkBtn('Spoken review', 'pg-btn is-sm', function () { openSpokenReviewOverlay(); }, { id: 'zivoVocabSpokenReviewBtn', ariaLabel: 'Open spoken review overlay' }));
        }
      }
    }
  }

  function enhanceAll() {
    try { ensureListenUi(); } catch (e) {}
    try { enhanceReviewAndVocabButtons(); } catch (e) {}
    try { enhanceSpeakingLab(); } catch (e) {}
    try { enhanceRecapButtons(); } catch (e) {}
    try { enhanceSettingsVoices(); } catch (e) {}
    try { enhanceNotesPage(); } catch (e) {}
  }
  var enhanceScheduled = false;
  function scheduleEnhance() {
    if (enhanceScheduled) return;
    enhanceScheduled = true;
    setTimeout(function () { enhanceScheduled = false; try { enhanceAll(); } catch (e) {} }, 60);
  }

  // ── Install hooks and observers ──────────────────────────────────────────
  function install() {
    try { injectStyles(); } catch (e) {}
    try { readCaptionPrefs(); applyCaptionPrefs(); } catch (e) {}
    try { installFetchWrapper(); } catch (e) {}
    try { installPlayAnswerWrapper(); } catch (e) {}
    try {
      if (typeof window.listenPlayIndex === 'function' && !window.__zivoListenWrapped) {
        window.__zivoListenWrapped = true;
        window.listenPlayIndex = voiceListenPlayIndex;
      }
    } catch (e) {}
    try {
      if (window.ZivoListen) {
        window.ZivoListen.seekSegment = seekListenSegment;
        window.ZivoListen.exportTxt = exportListenTxt;
        window.ZivoListen.exportSrt = exportListenSrt;
        window.ZivoListen.transcriptOpen = function () {
          var t = byId('listenTranscriptToggle'); if (t) t.click();
        };
      }
    } catch (e) {}
    try {
      window.ZivoVoicePipeline = {
        splitSentences: splitSentences,
        openSpokenReview: openSpokenReviewOverlay,
        closeSpokenReview: closeSpokenReviewOverlay,
        openLesson: openLessonViewer,
        closeLesson: closeLessonViewer,
        refreshReadingAttempts: refreshReadingAttempts,
        state: function () {
          return { transcriptOpen: !!(byId('listenTranscriptPanel') && !byId('listenTranscriptPanel').hidden),
            caption: { size: captionPrefs.size, contrast: captionPrefs.contrast },
            spokenReviewOpen: srPanelOpen(), spokenReviewPhase: srState.phase,
            noteListenWrapped: !!window.__zivoListenWrapped, playAnswerWrapped: !!window.__zivoPlayAnswerWrapped };
        }
      };
    } catch (e) {}
    srEnsureOverlay();
    enhanceAll();
    try {
      var obs = new MutationObserver(function () { scheduleEnhance(); });
      obs.observe(document.body, { childList: true, subtree: true });
    } catch (e) {}
    window.addEventListener('zivo-i18n-changed', function () { scheduleEnhance(); });
    document.addEventListener('visibilitychange', function () { if (!document.hidden) scheduleEnhance(); });
    setTimeout(function () { try { enhanceAll(); } catch (e) {} }, 400);
    setTimeout(function () { try { enhanceAll(); } catch (e) {} }, 1500);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', install);
  } else {
    install();
  }
})();
