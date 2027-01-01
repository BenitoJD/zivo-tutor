/* Client-side on-device TTS with NeuTTS Mini 1 (WebAssembly, runs in the browser).
 *
 * Live spoken replies, Listen, voice samples and learning chat call
 * window.ZivoClientTTS through window.ZivoEta.ttsAsync. The worker loads the
 * NeuTTS engine and Q8_0 GGUF weights from this origin once (~80 MB, kept in a
 * device-wide Cache Storage bucket shared across accounts and sign-ins), then
 * synthesizes 24 kHz mono speech from text without any server TTS API call.
 * Text never leaves the device.
 *
 * Streaming playback (`stream`) sends PCM chunks from the worker as they are
 * generated and schedules them on one Web Audio timeline, so sentences play
 * back to back without waiting at punctuation. A small PCM tightener trims
 * leading/trailing silence and shortens long model pauses.
 */
(function (global) {
  var VOICES = { arthur: 'en', nora: 'en', javier: 'es', valeria: 'es' };
  var VOICE_ALIASES = {
    mia: 'nora', af_heart: 'nora', chloe: 'nora', hf_alpha: 'nora',
    milo: 'arthur', hm_omega: 'arthur', dean: 'arthur'
  };
  var SAMPLE_RATE = 24000;
  var CACHE_MAX = 80;
  var STREAM_PART_GAP_SEC = 0.12;
  var STREAM_INTRA_GAP_SEC = 0.06;
  var worker = null;
  var nextId = 1;
  var pending = {};
  var warmPromise = null;
  var phase = 'idle';
  var statusText = '';
  var progress = { loaded: 0, total: 54083840 + 24452704 };
  var listeners = [];
  var cache = new Map();
  var sharedAudioCtx = null;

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

  /* ---- PCM silence tightening ---- */
  var TIGHTEN_DEFAULTS = {
    threshold: 0.006,
    maxSilence: 0.24,
    keepSilence: 0.18,
    leadSilence: 0.02,
    trailSilence: 0.04
  };

  function concatFloat(parts) {
    var total = 0;
    for (var i = 0; i < parts.length; i++) total += parts[i].length;
    if (!total) return new Float32Array(0);
    var out = new Float32Array(total);
    var at = 0;
    for (var j = 0; j < parts.length; j++) { out.set(parts[j], at); at += parts[j].length; }
    return out;
  }

  /* Streaming PCM cleanup. Speech blocks pass through unchanged; silence blocks
     are held until the next speech arrives so long punctuation pauses can be
     shortened to a natural gap while keeping the audio flowing. */
  function createSilenceTightener(sampleRate, options) {
    var sr = Number(sampleRate) || SAMPLE_RATE;
    var o = options || {};
    var threshold = o.threshold == null ? TIGHTEN_DEFAULTS.threshold : Number(o.threshold);
    var maxSilence = o.maxSilence == null ? TIGHTEN_DEFAULTS.maxSilence : Number(o.maxSilence);
    var keepSilence = o.keepSilence == null ? TIGHTEN_DEFAULTS.keepSilence : Number(o.keepSilence);
    var leadSamples = Math.max(0, Math.round((o.leadSilence == null ? TIGHTEN_DEFAULTS.leadSilence : Number(o.leadSilence)) * sr));
    var trailSamples = Math.max(0, Math.round((o.trailSilence == null ? TIGHTEN_DEFAULTS.trailSilence : Number(o.trailSilence)) * sr));
    var capSamples = Math.max(0, Math.round(maxSilence * sr));
    var keepSamples = Math.max(0, Math.min(capSamples, Math.round(keepSilence * sr)));
    if (capSamples && keepSamples > capSamples) keepSamples = capSamples;
    var blockSize = Math.max(1, Math.round(sr * 0.01));
    var carry = new Float32Array(0);
    var pending = [];
    var pendingLen = 0;
    var started = false;
    var flushed = false;

    function pendingAll() {
      if (!pendingLen) return new Float32Array(0);
      var out = concatFloat(pending);
      pending = [];
      pendingLen = 0;
      return out;
    }
    function pendingTail(n) {
      if (!pendingLen || n <= 0) { pending = []; pendingLen = 0; return new Float32Array(0); }
      var take = Math.min(n, pendingLen);
      var out = new Float32Array(take);
      var at = take;
      for (var i = pending.length - 1; i >= 0 && at > 0; i--) {
        var buf = pending[i];
        var use = Math.min(buf.length, at);
        out.set(buf.subarray(buf.length - use), at - use);
        at -= use;
      }
      pending = [];
      pendingLen = 0;
      return out;
    }

    function classify(buffer, start, len) {
      var max = 0;
      for (var i = start; i < start + len; i++) {
        var v = buffer[i];
        if (v < 0) v = -v;
        if (v > max) max = v;
      }
      return max < threshold;
    }

    function handleBlock(block, isSilence, out) {
      if (isSilence) {
        pending.push(block);
        pendingLen += block.length;
        return;
      }
      if (!started) {
        started = true;
        if (pendingLen > leadSamples) {
          var lead = pendingTail(leadSamples);
          if (lead.length) out.push(lead);
        } else if (pendingLen) {
          var all = pendingAll();
          if (all.length) out.push(all);
        }
      } else if (pendingLen) {
        var keep;
        if (pendingLen <= capSamples) keep = pendingAll();
        else keep = pendingTail(keepSamples);
        if (keep.length) out.push(keep);
      }
      out.push(block);
    }

    function processBuffer(buffer) {
      var out = [];
      var offset = 0;
      var n = buffer.length;
      while (offset + blockSize <= n) {
        var block = buffer.slice(offset, offset + blockSize);
        handleBlock(block, classify(buffer, offset, blockSize), out);
        offset += blockSize;
      }
      if (offset < n) {
        var tail = buffer.slice(offset);
        // Keep the leftover partial block until the next push or flush.
        carry = carry.length ? concatFloat([carry, tail]) : tail;
      } else {
        carry = new Float32Array(0);
      }
      return out.length ? concatFloat(out) : new Float32Array(0);
    }

    function push(chunk) {
      if (flushed || !chunk || !chunk.length) return new Float32Array(0);
      var buffer = carry.length ? concatFloat([carry, chunk]) : chunk;
      carry = new Float32Array(0);
      return processBuffer(buffer);
    }

    function flush() {
      if (flushed) return new Float32Array(0);
      flushed = true;
      var out = [];
      if (carry.length) {
        var tail = carry;
        carry = new Float32Array(0);
        handleBlock(tail, classify(tail, 0, tail.length), out);
      }
      if (!started) {
        var whole = pendingAll();
        if (whole.length) out.push(whole);
      } else if (pendingLen) {
        var trail = pendingLen > trailSamples ? pendingTail(trailSamples) : pendingAll();
        if (trail.length) out.push(trail);
      }
      return out.length ? concatFloat(out) : new Float32Array(0);
    }

    return { push: push, flush: flush };
  }

  function tightenPcm(pcm, sampleRate, options) {
    if (!pcm || !pcm.length) return new Float32Array(0);
    var tightener = createSilenceTightener(sampleRate || SAMPLE_RATE, options);
    var a = tightener.push(pcm);
    var b = tightener.flush();
    if (!a.length) return b;
    if (!b.length) return a;
    return concatFloat([a, b]);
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
      if (data.type === 'pcm' && entry) {
        if (typeof entry.onPcm === 'function') {
          try { entry.onPcm(data.pcm, data.part, data.sampleRate || SAMPLE_RATE); } catch (e) {}
        }
        return;
      }
      if (data.type === 'part_done' && entry) {
        if (typeof entry.onPartDone === 'function') {
          try { entry.onPartDone(data.part, data.samples); } catch (e) {}
        }
        return;
      }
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

  function sendRequest(job, handlers) {
    handlers = handlers || {};
    var id = nextId++;
    var promise = new Promise(function (resolve, reject) {
      if (!available()) { reject(new Error('On-device voice is not supported in this browser.')); return; }
      var w = ensureWorker();
      pending[id] = {
        resolve: resolve, reject: reject,
        onPcm: handlers.onPcm || null,
        onPartDone: handlers.onPartDone || null
      };
      try { w.postMessage(Object.assign({ id: id }, job)); }
      catch (e) { delete pending[id]; reject(e); }
    });
    return { id: id, promise: promise };
  }

  function request(job, handlers) {
    return sendRequest(job, handlers).promise;
  }

  function cancelJob(id) {
    var entry = pending[id];
    if (entry) {
      delete pending[id];
      try { entry.resolve(false); } catch (e) {}
    }
    if (worker) {
      try { worker.postMessage({ job: 'cancel', id: id }); } catch (e) {}
    }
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
        var tight = tightenPcm(pcm, SAMPLE_RATE);
        var wav = pcmToWav(tight.length ? tight : pcm, SAMPLE_RATE);
        var b64 = bytesToBase64(wav);
        var sec = Math.round((wav.length - 44) / 2 / SAMPLE_RATE * 1000) / 1000;
        var out = {
          ok: true, client: true, audio_b64: b64, audio_sec: sec, speed: 1,
          text: text, timing: null, cached: false, voice: voice, language: lang
        };
        cacheSet(key, out);
        emitStatus();
        return out;
      });
  }

  /* ---- Gapless streamed playback ---- */
  function audioContextCtor() {
    return global.AudioContext || global.webkitAudioContext || null;
  }

  function getSharedAudioContext() {
    if (sharedAudioCtx) return sharedAudioCtx;
    var AC = audioContextCtor();
    if (!AC) return null;
    try { sharedAudioCtx = new AC(); } catch (e) { return null; }
    return sharedAudioCtx;
  }

  function resumeAudioContext(ctx) {
    if (!ctx || ctx.state !== 'suspended' || typeof ctx.resume !== 'function') return;
    try {
      var p = ctx.resume();
      if (p && typeof p.catch === 'function') p.catch(function () {});
    } catch (e) {}
  }

  function clampRate(value) {
    var n = Number(value);
    if (!isFinite(n) || n <= 0) return 1;
    return Math.max(0.25, Math.min(4, n));
  }

  function createStreamPlayer(options) {
    options = options || {};
    var ctx = getSharedAudioContext();
    if (!ctx) return null;
    var gain = null;
    try {
      gain = ctx.createGain();
      gain.gain.value = options.volume == null ? 1 : Math.max(0, Math.min(1, Number(options.volume)));
      gain.connect(ctx.destination);
    } catch (e) { return null; }
    var leadSec = 0.045;
    var rate = clampRate(options.speed);
    var stopped = false, paused = false, ended = false, synthesisDone = false;
    var received = [];
    var receivedSamples = 0;
    var scheduledContentEnd = 0;
    var nextAt = 0;
    var active = [];
    var anchorCtx = 0;
    var anchorContent = 0;
    var anchorValid = false;
    var pausedAt = 0;
    var finished = false;

    function stopSources() {
      var list = active;
      active = [];
      for (var i = 0; i < list.length; i++) {
        var item = list[i];
        try { item.src.onended = null; } catch (e) {}
        try { item.src.stop(); } catch (e) {}
        try { item.src.disconnect(); } catch (e) {}
      }
    }

    function contentTotal() { return receivedSamples / SAMPLE_RATE; }

    function currentTime() {
      if (finished) return contentTotal();
      if (paused) return pausedAt;
      if (!anchorValid) return 0;
      var t = anchorContent + Math.max(0, ctx.currentTime - anchorCtx) * rate;
      var maxContent = Math.min(scheduledContentEnd, contentTotal());
      if (t > maxContent) t = maxContent;
      if (t < 0) t = 0;
      return t;
    }

    function finish(natural) {
      if (finished || stopped) return;
      finished = true;
      ended = true;
      stopped = true;
      stopSources();
      try { gain.disconnect(); } catch (e) {}
      if (typeof options.onFinish === 'function') {
        try { options.onFinish(!!natural); } catch (e) {}
      }
    }

    function finishIfDone() {
      if (finished || stopped || paused || ended) return;
      if (!synthesisDone) return;
      if (receivedSamples === 0) { finish(false); return; }
      if (active.length === 0 && scheduledContentEnd >= contentTotal() - 0.0005) finish(true);
    }

    function scheduleChunk(pcm, contentStart) {
      if (!pcm || !pcm.length || finished || stopped) return;
      var now = ctx.currentTime;
      var contiguous = anchorValid && !paused
        && Math.abs(scheduledContentEnd - contentStart) < 0.0005
        && nextAt > now + 0.006;
      var startAt;
      if (contiguous) {
        startAt = nextAt;
      } else {
        startAt = now + leadSec;
        if (anchorValid && !paused && Math.abs(scheduledContentEnd - contentStart) < 0.0005 && nextAt > startAt) {
          startAt = nextAt;
        }
        anchorCtx = startAt;
        anchorContent = contentStart;
        anchorValid = true;
      }
      var buffer;
      try {
        buffer = ctx.createBuffer(1, pcm.length, SAMPLE_RATE);
        if (typeof buffer.copyToChannel === 'function') buffer.copyToChannel(pcm, 0);
        else buffer.getChannelData(0).set(pcm);
      } catch (e) {
        return;
      }
      var source;
      try {
        source = ctx.createBufferSource();
        source.buffer = buffer;
        source.playbackRate.value = rate;
        source.connect(gain);
      } catch (e) {
        return;
      }
      source.onended = function () {
        var idx = active.indexOf(item);
        if (idx >= 0) active.splice(idx, 1);
        if (finished || stopped || paused) return;
        if (active.length === 0) finishIfDone();
      };
      var item = { src: source, startAt: startAt, contentStart: contentStart, samples: pcm.length };
      active.push(item);
      try { source.start(startAt); } catch (e) {
        var at = active.indexOf(item);
        if (at >= 0) active.splice(at, 1);
        return;
      }
      var duration = (pcm.length / SAMPLE_RATE) / rate;
      nextAt = startAt + duration;
      scheduledContentEnd = contentStart + pcm.length / SAMPLE_RATE;
    }

    function rescheduleFrom(pos) {
      stopSources();
      anchorValid = false;
      nextAt = 0;
      scheduledContentEnd = pos;
      var acc = 0;
      var sr = SAMPLE_RATE;
      var startedAny = false;
      for (var i = 0; i < received.length; i++) {
        var chunk = received[i];
        var chunkStart = acc / sr;
        var chunkEnd = (acc + chunk.length) / sr;
        if (chunkEnd <= pos + 1e-6) { acc += chunk.length; continue; }
        var offsetSamples = 0;
        if (chunkStart < pos) offsetSamples = Math.max(0, Math.min(chunk.length, Math.round((pos - chunkStart) * sr)));
        var slice = offsetSamples > 0 ? chunk.subarray(offsetSamples) : chunk;
        if (slice.length) {
          var contentStart = Math.max(chunkStart, pos);
          if (!startedAny) {
            scheduledContentEnd = contentStart;
            startedAny = true;
          }
          scheduleChunk(slice, contentStart);
        }
        acc += chunk.length;
      }
      if (!startedAny) scheduledContentEnd = pos;
      resumeAudioContext(ctx);
      if (startedAny && synthesisDone) finishIfDone();
    }

    function enqueue(pcm) {
      if (finished || stopped || !pcm || !pcm.length) return;
      var contentStart = receivedSamples / SAMPLE_RATE;
      received.push(pcm);
      receivedSamples += pcm.length;
      if (!paused) {
        if (ctx.state === 'suspended') resumeAudioContext(ctx);
        scheduleChunk(pcm, contentStart);
      }
    }

    function pause() {
      if (finished || stopped || paused || ended) return;
      pausedAt = currentTime();
      paused = true;
      stopSources();
      anchorValid = false;
      nextAt = 0;
    }

    function resume() {
      if (finished || stopped || !paused || ended) return;
      paused = false;
      rescheduleFrom(pausedAt);
    }

    function setRate(value) {
      var nextRate = clampRate(value);
      if (Math.abs(nextRate - rate) < 0.0005) return;
      if (finished || stopped || ended) { rate = nextRate; return; }
      if (paused) { rate = nextRate; return; }
      if (!receivedSamples) { rate = nextRate; return; }
      var pos = currentTime();
      stopSources();
      rate = nextRate;
      rescheduleFrom(pos);
    }

    function synthesisComplete() {
      if (finished || stopped) return;
      synthesisDone = true;
      if (receivedSamples === 0) { finish(false); return; }
      finishIfDone();
    }

    function stop() { finish(false); }

    return {
      enqueue: enqueue,
      pause: pause,
      resume: resume,
      setRate: setRate,
      stop: stop,
      synthesisDone: synthesisComplete,
      currentTime: currentTime,
      totalDuration: function () { return synthesisDone ? contentTotal() : NaN; },
      contentLength: contentTotal,
      isPaused: function () { return paused; },
      isEnded: function () { return ended; },
      isSynthesisDone: function () { return synthesisDone; },
      rate: function () { return rate; }
    };
  }

  /* Stream a reply or list of reply parts on one continuous Web Audio timeline.
     opts: { text, parts, voice, language, speed, volume, tighten }
     Returns a handle with done (Promise<boolean>), stop, pause, resume, setRate,
     currentTime, duration, paused, ended, partInfo(i), partClock(i), parts. */
  function stream(opts) {
    opts = opts || {};
    var baseLangCode = opts.language || opts.lang;
    var lang = languageFor(baseLangCode);
    var voice = voiceFor(opts.voice, baseLangCode);
    var rate = clampRate(opts.speed == null ? 1 : opts.speed);
    var rawParts = Array.isArray(opts.parts)
      ? opts.parts.map(function (p) { return String(p == null ? '' : p); })
      : [String(opts.text == null ? '' : opts.text)];
    var flatParts = [];
    var flatGroup = [];
    var groupState = rawParts.map(function () {
      return { start: null, end: 0, done: true, totalFlats: 0, doneFlats: 0 };
    });
    for (var gi = 0; gi < rawParts.length; gi++) {
      var rawText = rawParts[gi].trim();
      if (!rawText) continue;
      var spokenPart = toSpokenScript(rawText);
      var pieces = splitText(spokenPart, lang);
      if (!pieces.length) continue;
      groupState[gi].done = false;
      for (var pi = 0; pi < pieces.length; pi++) {
        flatParts.push(pieces[pi]);
        flatGroup.push(gi);
        groupState[gi].totalFlats++;
      }
    }

    var resolveDone = null;
    var handle = {
      id: 0,
      ok: true,
      error: null,
      parts: groupState.length,
      done: new Promise(function (resolve) { resolveDone = resolve; }),
      stop: function () { finish(false); cancelJob(handle.id); },
      pause: function () { if (player) player.pause(); },
      resume: function () { if (player) player.resume(); },
      setRate: function (value) { if (player) player.setRate(value); },
      currentTime: function () { return player ? player.currentTime() : 0; },
      duration: function () { return player ? player.totalDuration() : NaN; },
      paused: function () { return player ? player.isPaused() : true; },
      ended: function () { return player ? player.isEnded() : true; },
      rate: function () { return player ? player.rate() : rate; },
      partInfo: function (index) {
        var g = groupState[index];
        if (!g) return null;
        var start = g.start == null ? null : g.start;
        var end = g.end || (start || 0);
        return {
          start: start,
          end: end,
          duration: g.done ? Math.max(0, end - (start || 0)) : NaN,
          done: !!g.done
        };
      },
      partClock: function (index) {
        return {
          get currentTime() {
            var g = groupState[index];
            if (!g || g.start == null) return 0;
            var t = handle.currentTime() - g.start;
            if (t < 0) t = 0;
            if (g.done) t = Math.min(t, Math.max(0, g.end - g.start));
            return t;
          },
          get duration() {
            var g = groupState[index];
            return (g && g.done) ? Math.max(0, g.end - (g.start || 0)) : NaN;
          },
          get paused() { return handle.paused(); },
          get ended() {
            var g = groupState[index];
            if (!g || !g.done) return false;
            return handle.ended() || handle.currentTime() >= g.end - 0.01;
          },
          get playbackRate() { return handle.rate(); }
        };
      },
      clock: function () {
        return {
          get currentTime() { return handle.currentTime(); },
          get duration() {
            var d = handle.duration();
            return isFinite(d) ? d : NaN;
          },
          get paused() { return handle.paused(); },
          get ended() { return handle.ended(); },
          get playbackRate() { return handle.rate(); }
        };
      }
    };

    var settled = false;
    var player = null;
    var requestInfo = null;
    var flatState = flatParts.map(function (_, i) {
      return { group: flatGroup[i], started: false, done: false, start: 0, end: 0, samples: 0 };
    });
    var tighteners = flatParts.map(function () { return createSilenceTightener(SAMPLE_RATE, opts.tighten || {}); });
    var hasAudio = false;
    var lastAudioGroup = -1;

    function finish(ok) {
      if (settled) return;
      settled = true;
      handle.ok = !!ok;
      if (player && !player.isEnded()) {
        try { player.stop(); } catch (e) {}
      }
      if (resolveDone) { try { resolveDone(!!ok); } catch (e) {} }
    }

    function fail(err) {
      if (settled) return;
      handle.ok = false;
      handle.error = err instanceof Error ? err : new Error(String(err || 'On-device voice failed.'));
      finish(false);
    }

    function enqueueGap(seconds) {
      if (!player || seconds <= 0) return;
      var n = Math.round(seconds * SAMPLE_RATE);
      if (n > 0) player.enqueue(new Float32Array(n));
    }

    function emitProcessed(flatIndex, out) {
      if (!out || !out.length || settled || !player) return;
      var st = flatState[flatIndex];
      var group = flatGroup[flatIndex];
      var g = groupState[group];
      if (!st.started) {
        if (hasAudio) enqueueGap(lastAudioGroup === group ? STREAM_INTRA_GAP_SEC : STREAM_PART_GAP_SEC);
        st.started = true;
        st.start = player.contentLength();
        if (g.start == null) g.start = st.start;
        lastAudioGroup = group;
      }
      player.enqueue(out);
      hasAudio = true;
      st.samples += out.length;
      st.end = player.contentLength();
      if (st.end > g.end) g.end = st.end;
    }

    if (!available()) {
      fail(new Error('On-device voice is not supported in this browser.'));
      return handle;
    }
    if (!audioContextCtor()) {
      fail(new Error('Streaming voice playback is not supported in this browser.'));
      return handle;
    }
    if (!flatParts.length) {
      fail(new Error('Nothing to speak.'));
      return handle;
    }
    player = createStreamPlayer({
      speed: rate,
      volume: opts.volume,
      onFinish: function (natural) { finish(!!natural); }
    });
    if (!player) {
      fail(new Error('Could not open the on-device audio stream.'));
      return handle;
    }
    handle.clock(); // keep shape stable
    var totalFlats = flatParts.length;
    requestInfo = sendRequest({
      job: 'stream',
      voice: voice,
      lang: lang,
      parts: flatParts,
      seed: (Math.random() * 0x7fffffff) >>> 0
    }, {
      onPcm: function (pcm, flatIndex) {
        if (settled) return;
        var fi = Number(flatIndex);
        if (!(fi >= 0 && fi < totalFlats) || !pcm || !pcm.length) return;
        var out = tighteners[fi].push(pcm);
        emitProcessed(fi, out);
      },
      onPartDone: function (flatIndex) {
        if (settled) return;
        var fi = Number(flatIndex);
        if (!(fi >= 0 && fi < totalFlats)) return;
        var out = tighteners[fi].flush();
        emitProcessed(fi, out);
        var st = flatState[fi];
        if (st.done) return;
        st.done = true;
        var g = groupState[st.group];
        g.doneFlats++;
        if (g.doneFlats >= g.totalFlats) {
          g.done = true;
          if (g.start == null) g.start = player.contentLength();
          if (st.end > g.end) g.end = st.end;
          if (g.start != null && g.end < g.start) g.end = g.start;
        }
      }
    });
    handle.id = requestInfo.id;
    requestInfo.promise.then(function (done) {
      if (settled) return;
      if (done === false) { finish(false); return; }
      if (!hasAudio) { fail(new Error('The voice engine returned no audio.')); return; }
      player.synthesisDone();
    }, function (err) {
      if (settled) return;
      fail(err);
    });
    return handle;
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
    stream: stream,
    status: status,
    onStatus: onStatus,
    reset: reset,
    _test: {
      toSpokenScript: toSpokenScript,
      splitText: splitText,
      tightenPcm: tightenPcm,
      createSilenceTightener: createSilenceTightener,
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
    try {
      if (!available()) return;
      var nav = (typeof navigator !== 'undefined') ? navigator : null;
      if (nav && nav.onLine === false) return;
      var conn = nav && (nav.connection || nav.mozConnection || nav.webkitConnection);
      if (conn && (conn.saveData || /(^|-)2g$/.test(String(conn.effectiveType || '')))) return;
      warmup().catch(function () {});
    } catch (e) {}
  }
  try {
    if (typeof document !== 'undefined' && typeof window !== 'undefined') {
      if (document.readyState === 'complete') setTimeout(autoWarm, 800);
      else window.addEventListener('load', function () { setTimeout(autoWarm, 800); }, { once: true });
      var unlock = function () {
        var ctx = getSharedAudioContext();
        resumeAudioContext(ctx);
      };
      ['pointerdown', 'keydown', 'touchstart'].forEach(function (name) {
        try { document.addEventListener(name, unlock, { passive: true }); } catch (e) {}
      });
    }
  } catch (e) {}
})(typeof window !== 'undefined' ? window : globalThis);
