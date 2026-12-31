/* Client-side on-device TTS with NeuTTS Mini 1 (WebAssembly, runs in the browser).
 *
 * Live spoken replies, Listen, voice samples and learning chat call
 * window.ZivoClientTTS through window.ZivoEta.ttsAsync. The worker loads the
 * NeuTTS engine and Q8_0 GGUF weights from this origin once (~80 MB, kept in a
 * device-wide Cache Storage bucket shared across accounts and sign-ins), then
 * synthesizes 24 kHz mono speech from text without any server TTS API call.
 * Text never leaves the device.
 */
(function (global) {
  var VOICES = { arthur: 'en', nora: 'en', javier: 'es', valeria: 'es' };
  var VOICE_ALIASES = {
    mia: 'nora', af_heart: 'nora', chloe: 'nora', hf_alpha: 'nora',
    milo: 'arthur', hm_omega: 'arthur', dean: 'arthur'
  };
  var SAMPLE_RATE = 24000;
  var CACHE_MAX = 80;
  var worker = null;
  var nextId = 1;
  var pending = {};
  var warmPromise = null;
  var phase = 'idle';
  var statusText = '';
  var progress = { loaded: 0, total: 54083840 + 24452704 };
  var listeners = [];
  var cache = new Map();

  function baseLang(raw) {
    var s = String(raw == null ? '' : raw).trim().toLowerCase().replace(/_/g, '-');
    return s ? s.split('-')[0] : '';
  }

  function languageFor(lang) {
    return baseLang(lang) === 'es' ? 'es' : 'en';
  }

  function voiceFor(voice, lang) {
    var v = String(voice == null ? '' : voice).trim().toLowerCase();
    if (VOICE_ALIASES[v]) v = VOICE_ALIASES[v];
    if (VOICES[v]) return v;
    return languageFor(lang) === 'es' ? 'javier' : 'arthur';
  }

  /* Lightweight speakable cleanup: strip markdown, expand symbols/currency and the
     most common math notation so the voice reads the meaning rather than markup. */
  function toSpokenScript(raw) {
    var s = String(raw == null ? '' : raw).replace(/\r\n?/g, '\n');
    if (!s.trim()) return '';
    s = s.replace(/```[^\n]*\n?/g, ' ');
    s = s.replace(/\[([^\]\n]+)\]\((?:https?:\/\/)[^)\s]+\)/g, '$1');
    s = s.replace(/`([^`]+)`/g, '$1');
    s = s.replace(/\*\*([^*]+)\*\*/g, '$1').replace(/__([^_]+)__/g, '$1').replace(/~~([^~]+)~~/g, '$1');
    s = s.replace(/\*([^*\n]+)\*/g, '$1');
    s = s.replace(/^\s{0,3}#{1,6}\s+/gm, '').replace(/^\s{0,3}>\s?/gm, '').replace(/^\s{0,3}[-*+]\s+/gm, '');
    s = s.replace(/\$\$([\s\S]+?)\$\$/g, ' $1 ').replace(/\\\[([\s\S]+?)\\\]/g, ' $1 ').replace(/\\\(([\s\S]+?)\\\)/g, ' $1 ');
    s = s.replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, '($1) over ($2)');
    s = s.replace(/\\sqrt\s*\{([^{}]*)\}/g, 'square root of $1');
    s = s.replace(/\^\s*\{?\s*2\s*\}?/g, ' squared ').replace(/\^\s*\{?\s*3\s*\}?/g, ' cubed ');
    s = s.replace(/_\s*\{?([A-Za-z0-9]+)\}?/g, ' sub $1');
    s = s.replace(/\\[A-Za-z]+/g, ' ');
    s = s.replace(/[{}]/g, ' ');
    s = s.replace(/\$(\d(?:[\d,]*\d)?(?:\.\d+)?)(?![\w])/g, '$1 dollars');
    s = s.replace(/€(\d(?:[\d,]*\d)?(?:\.\d+)?)/g, '$1 euros');
    s = s.replace(/£(\d(?:[\d,]*\d)?(?:\.\d+)?)/g, '$1 pounds');
    s = s.replace(/₹(\d(?:[\d,]*\d)?(?:\.\d+)?)/g, '$1 rupees');
    var symbols = [
      ['°C', ' degrees Celsius '], ['°F', ' degrees Fahrenheit '], ['°', ' degrees '],
      ['×', ' times '], ['÷', ' divided by '], ['±', ' plus or minus '],
      ['≤', ' less than or equal to '], ['≥', ' greater than or equal to '], ['≠', ' not equal to '],
      ['≈', ' approximately '], ['∞', ' infinity '], ['√', ' square root of '],
      ['²', ' squared '], ['³', ' cubed '], ['→', ' leads to '], ['←', ' comes from '],
      ['⇒', ' implies '], ['∴', ' therefore '], ['π', ' pi '], ['∑', ' sum of '],
      ['∫', ' integral of '], ['−', ' minus '], ['\u2013', ' to '],
    ];
    for (var i = 0; i < symbols.length; i++) s = s.split(symbols[i][0]).join(symbols[i][1]);
    s = s.replace(/%/g, ' percent ');
    s = s.replace(/_/g, ' ');
    s = s.replace(/\$/g, ' ');
    s = s.replace(/[ \t]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim();
    return s;
  }

  /* Split text into NeuTTS call-sized parts: about 220 characters for Latin scripts
     (the engine speaks at most ~30 s per call), 90 for Korean and 50 for CJK. */
  function splitText(raw, lang) {
    var text = String(raw == null ? '' : raw).replace(/\r\n?/g, '\n');
    if (!text.trim()) return [];
    var base = baseLang(lang);
    var max = (base === 'zh' || base === 'ja') ? 50 : (base === 'ko' ? 90 : 220);
    var out = [];
    function meaningful(t) { return !!(t && /[\p{L}\p{N}]/u.test(t)); }
    function push(t) {
      var s = String(t || '').trim();
      if (meaningful(s)) out.push(s);
    }
    function splitRecursive(part, level) {
      var s = String(part || '');
      if (!s.trim()) return;
      if (s.length <= max) { push(s); return; }
      var levels = [
        /[^.!?…]+(?:[.!?…]+["'”’)\]]*\s*|$)/gu,
        /[^,;:，、；：]+(?:[,;:，、；：]+\s*|$)/gu,
        /\S+\s*/gu,
      ];
      if (level < levels.length) {
        var pieces = s.match(levels[level]);
        if (pieces && pieces.length > 1) {
          for (var i = 0; i < pieces.length; i++) splitRecursive(pieces[i], level + 1);
          return;
        }
        splitRecursive(s, level + 1);
        return;
      }
      for (var at = 0; at < s.length; at += max) push(s.slice(at, at + max));
    }
    var paragraphs = text.split(/\n+/);
    for (var p = 0; p < paragraphs.length; p++) {
      if (!meaningful(paragraphs[p])) continue;
      splitRecursive(paragraphs[p].trim() + ' ', 0);
    }
    return out;
  }

  function pcmToWav(pcm, rate) {
    var sr = rate || SAMPLE_RATE;
    var n = pcm.length;
    var buffer = new ArrayBuffer(44 + n * 2);
    var view = new DataView(buffer);
    function str(at, value) { for (var i = 0; i < value.length; i++) view.setUint8(at + i, value.charCodeAt(i)); }
    str(0, 'RIFF'); view.setUint32(4, 36 + n * 2, true); str(8, 'WAVE');
    str(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
    view.setUint16(22, 1, true); view.setUint32(24, sr, true); view.setUint32(28, sr * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    str(36, 'data'); view.setUint32(40, n * 2, true);
    var at = 44;
    for (var i = 0; i < n; i++) {
      var x = pcm[i];
      if (x > 1) x = 1; else if (x < -1) x = -1;
      view.setInt16(at, Math.round(x * 32767), true);
      at += 2;
    }
    return new Uint8Array(buffer);
  }

  function bytesToBase64(bytes) {
    var chunks = [];
    var step = 0x8000;
    for (var i = 0; i < bytes.length; i += step) {
      chunks.push(String.fromCharCode.apply(null, bytes.subarray(i, i + step)));
    }
    return btoa(chunks.join(''));
  }

  function available() {
    try {
      if (global.__ZIVO_DISABLE_CLIENT_TTS__ === true) return false;
      return typeof Worker !== 'undefined' && typeof WebAssembly !== 'undefined'
        && typeof fetch === 'function' && typeof Blob !== 'undefined' && typeof btoa === 'function';
    } catch (e) { return false; }
  }

  function status() {
    return { state: phase, loaded: progress.loaded, total: progress.total, text: statusText };
  }

  function emitStatus() {
    var detail = status();
    for (var i = 0; i < listeners.length; i++) {
      try { listeners[i](detail); } catch (e) {}
    }
    try { global.dispatchEvent(new CustomEvent('zivo-tts-status', { detail: detail })); } catch (e) {}
  }

  function onStatus(fn) {
    if (typeof fn !== 'function') return function () {};
    listeners.push(fn);
    try { fn(status()); } catch (e) {}
    return function () { var i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); };
  }

  function ensureWorker() {
    if (worker) return worker;
    var w = new Worker('/features/tts_worker.js', { type: 'module' });
    worker = w;
    w.onmessage = function (event) {
      var data = event.data || {};
      if (data.type === 'status') {
        if (data.phase === 'loading' && phase !== 'loading') progress = { loaded: 0, total: 54083840 + 24452704 };
        phase = data.phase || phase;
        statusText = data.text || statusText;
        emitStatus();
        return;
      }
      if (data.type === 'progress') {
        phase = 'loading';
        progress = { loaded: Number(data.loaded || 0), total: Number(data.total || progress.total) };
        var pct = progress.total > 0 ? Math.min(100, Math.round(progress.loaded / progress.total * 100)) : 0;
        statusText = data.cached
          ? 'Opening the saved on-device voice…'
          : ('Downloading the on-device voice model (one time, ~80 MB)… ' + pct + '%');
        emitStatus();
        return;
      }
      var id = data.id;
      var entry = pending[id];
      if (data.type === 'audio' && entry) {
        delete pending[id];
        try { entry.resolve(data.pcm, data.sampleRate || SAMPLE_RATE); } catch (e) { try { entry.reject(e); } catch (e2) {} }
        return;
      }
      if (data.type === 'done' && entry) {
        delete pending[id];
        try { entry.resolve(true); } catch (e) {}
        return;
      }
      if (data.type === 'error') {
        if (entry) {
          delete pending[id];
          try { entry.reject(new Error(data.message || 'On-device voice failed.')); } catch (e) {}
        }
        if (phase === 'loading') phase = 'error';
        statusText = data.message || 'On-device voice failed.';
        emitStatus();
      }
    };
    w.onerror = function (event) {
      var entries = pending;
      pending = {};
      if (worker === w) worker = null;
      phase = 'error';
      statusText = 'Could not start the on-device voice worker.';
      emitStatus();
      for (var id in entries) {
        if (entries[id] && entries[id].reject) {
          try { entries[id].reject(new Error((event && event.message) || statusText)); } catch (e) {}
        }
      }
      try { w.terminate(); } catch (e) {}
    };
    return w;
  }

  function request(job) {
    return new Promise(function (resolve, reject) {
      if (!available()) { reject(new Error('On-device voice is not supported in this browser.')); return; }
      var w = ensureWorker();
      var id = nextId++;
      pending[id] = { resolve: resolve, reject: reject };
      try { w.postMessage(Object.assign({ id: id }, job)); }
      catch (e) { delete pending[id]; reject(e); }
    });
  }

  function warmup() {
    if (!available()) return Promise.reject(new Error('On-device voice is not supported in this browser.'));
    if (phase === 'ready') return Promise.resolve(true);
    if (warmPromise) return warmPromise;
    warmPromise = request({ job: 'warmup' }).then(function (res) {
      warmPromise = null;
      return res;
    }, function (err) {
      warmPromise = null;
      throw err;
    });
    return warmPromise;
  }

  function cacheSet(key, value) {
    cache.set(key, value);
    while (cache.size > CACHE_MAX) {
      var first = cache.keys().next();
      if (first.done) break;
      cache.delete(first.value);
    }
  }

  function speak(opts) {
    opts = opts || {};
    var text = String(opts.text == null ? '' : opts.text).trim();
    if (!text) return Promise.reject(new Error('No text to speak.'));
    var baseLangCode = opts.language || opts.lang;
    var lang = languageFor(baseLangCode);
    var voice = voiceFor(opts.voice, baseLangCode);
    var spoken = toSpokenScript(text);
    var parts = splitText(spoken, lang);
    if (!parts.length) return Promise.reject(new Error('Nothing to speak.'));
    var key = voice + '|' + lang + '|' + spoken;
    var hit = cache.get(key);
    if (hit) {
      cache.delete(key); cache.set(key, hit);
      return Promise.resolve(Object.assign({}, hit, { cached: true }));
    }
    return request({ job: 'speak', voice: voice, lang: lang, parts: parts, seed: (Math.random() * 0x7fffffff) >>> 0 })
      .then(function (pcm) {
        var wav = pcmToWav(pcm, SAMPLE_RATE);
        var b64 = bytesToBase64(wav);
        var sec = Math.round((pcm.length / SAMPLE_RATE) * 1000) / 1000;
        var out = {
          ok: true, client: true, audio_b64: b64, audio_sec: sec, speed: 1,
          text: text, timing: null, cached: false, voice: voice, language: lang
        };
        cacheSet(key, out);
        emitStatus();
        return out;
      });
  }

  function reset() {
    var entries = pending;
    pending = {};
    for (var id in entries) {
      if (entries[id] && entries[id].reject) {
        try { entries[id].reject(new Error('On-device voice was reset.')); } catch (e) {}
      }
    }
    if (worker) { try { worker.terminate(); } catch (e) {} }
    worker = null; phase = 'idle'; statusText = ''; cache.clear(); warmPromise = null;
    progress = { loaded: 0, total: 54083840 + 24452704 };
  }

  global.ZivoClientTTS = {
    available: available,
    warmup: warmup,
    speak: speak,
    status: status,
    onStatus: onStatus,
    reset: reset,
    _test: {
      toSpokenScript: toSpokenScript,
      splitText: splitText,
      pcmToWav: pcmToWav,
      bytesToBase64: bytesToBase64,
      voiceFor: voiceFor,
      languageFor: languageFor
    }
  };

  // Warm the on-device voice engine and weights in the background on app open,
  // silently. The worker keeps the two GGUF weights and voices in device-wide
  // Cache Storage (plus the browser HTTP cache), so a device downloads the
  // ~80 MB once and reuses it after sign-out or an account switch.
  function autoWarm() {
    try { if (available()) warmup().catch(function () {}); } catch (e) {}
  }
  try {
    if (typeof document !== 'undefined' && typeof window !== 'undefined') {
      if (document.readyState === 'complete') setTimeout(autoWarm, 800);
      else window.addEventListener('load', function () { setTimeout(autoWarm, 800); }, { once: true });
    }
  } catch (e) {}
})(typeof window !== 'undefined' ? window : globalThis);
