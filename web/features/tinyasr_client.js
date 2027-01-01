/* Zivo client-side TinyASR speech recognition (browser WebAssembly worker).
 *
 * Audio stays in this browser tab: live microphone PCM and recorded blobs are
 * decoded locally and recognized by TinyASR in a Web Worker. Only resulting
 * text and timing metadata are sent to Zivo endpoints.
 *
 * Public API (window.ZivoTinyASR):
 *   supported() -> boolean
 *   languageCode(raw) -> 'en' | 'es' | 'hi' | 'mr' (or another shipped base)
 *   warm() -> Promise (loads WASM + VAD in the background)
 *   preload(lang, onProgress) -> Promise (loads the preferred speech pack once; auto-run on app open)
 *   startLive(lang, {onUpdate, onProgress, onStatus, beam}) -> Promise<session>
 *     session.push(Float32Array 16 kHz) / session.finish() -> Promise<{text,...}> / session.cancel()
 *   transcribeBlob(blob, lang, {onProgress, onStatus}) -> Promise<{ok,text,words,language,duration_sec,...}>
 *   transcribePcm(pcm16k, lang, opts) -> Promise<...>
 */
(function () {
  'use strict';
  if (window.ZivoTinyASR) return;

  var ASSET = '/api/tinyasr/asset?name=';
  var MODEL_BY_LANG = {
    en: 'en-es-it-pt.tzf', es: 'en-es-it-pt.tzf', it: 'en-es-it-pt.tzf', pt: 'en-es-it-pt.tzf',
    hi: 'hi-mr-ur.tzf', mr: 'hi-mr-ur.tzf', ur: 'hi-mr-ur.tzf'
  };
  var LANG_ALIASES = {
    english: 'en', eng: 'en', spanish: 'es', espanol: 'es', 'español': 'es', castellano: 'es',
    hindi: 'hi', marathi: 'mr', italian: 'it', portuguese: 'pt', urdu: 'ur'
  };
  var MODEL_LANG = { 'en-es-it-pt.tzf': 'en', 'hi-mr-ur.tzf': 'hi' };

  function supported() {
    try {
      return typeof WebAssembly === 'object' && typeof Worker !== 'undefined'
        && typeof fetch === 'function' && typeof TextDecoder !== 'undefined'
        && typeof (window.AudioContext || window.webkitAudioContext) === 'function';
    } catch (e) { return false; }
  }

  function languageCode(raw) {
    var val = String(raw == null ? '' : raw).trim().toLowerCase().replace(/_/g, '-');
    if (!val) return 'en';
    if (LANG_ALIASES[val]) return LANG_ALIASES[val];
    var base = val.split('-')[0];
    if (LANG_ALIASES[base]) return LANG_ALIASES[base];
    if (MODEL_BY_LANG[base]) return base;
    return 'en';
  }

  function wordsText(words) {
    var out = '';
    for (var i = 0; i < (words || []).length; i++) {
      var w = words[i] || {};
      var t = String(w.text != null ? w.text : (w.word != null ? w.word : ''));
      if (!t) continue;
      if (out && !w.join) out += ' ';
      out += t;
    }
    return out.replace(/[ \t]+\n/g, '\n').trim();
  }

  function readBlobArrayBuffer(blob) {
    if (blob && typeof blob.arrayBuffer === 'function') return blob.arrayBuffer();
    return new Promise(function (resolve, reject) {
      try {
        var fr = new FileReader();
        fr.onload = function () { resolve(fr.result); };
        fr.onerror = function () { reject(fr.error || new Error('Could not read that recording.')); };
        fr.onabort = function () { reject(fr.error || new Error('Could not read that recording.')); };
        fr.readAsArrayBuffer(blob);
      } catch (e) { reject(e); }
    });
  }

  function resampleBufferTo16k(buffer) {
    var channels = buffer.numberOfChannels || 1, len = buffer.length, sr = buffer.sampleRate || 16000;
    var mono = new Float32Array(len);
    for (var c = 0; c < channels; c++) {
      var data = buffer.getChannelData(c);
      for (var i = 0; i < len; i++) mono[i] += data[i] / channels;
    }
    if (sr === 16000) return mono;
    var ratio = sr / 16000;
    var outLen = Math.max(1, Math.floor(len / ratio));
    var out = new Float32Array(outLen);
    if (ratio > 1) {
      for (var j = 0; j < outLen; j++) {
        var start = Math.floor(j * ratio);
        var end = Math.min(len, Math.max(start + 1, Math.floor((j + 1) * ratio)));
        var sum = 0;
        for (var k = start; k < end; k++) sum += mono[k];
        out[j] = sum / (end - start);
      }
    } else {
      for (var m = 0; m < outLen; m++) {
        var pos = m * ratio, i0 = Math.floor(pos), frac = pos - i0;
        var a = mono[i0], b = i0 + 1 < len ? mono[i0 + 1] : a;
        out[m] = a + (b - a) * frac;
      }
    }
    return out;
  }

  function decodeBlobToPcm(blob) {
    return new Promise(function (resolve, reject) {
      if (!blob) { reject(new Error('No audio to transcribe.')); return; }
      if (typeof blob.size === 'number' && blob.size === 0) { reject(new Error('No audio to transcribe.')); return; }
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) { reject(new Error('Audio decoding is not supported in this browser.')); return; }
      var ctx;
      try { ctx = new Ctx(); } catch (e) { reject(e); return; }
      var settled = false;
      function closeCtx() {
        try {
          var cp = ctx.close();
          if (cp && typeof cp.catch === 'function') cp.catch(function () {});
        } catch (e) {}
      }
      function done(buf) {
        if (settled) return; settled = true;
        closeCtx();
        try {
          var pcm = resampleBufferTo16k(buf);
          if (!pcm || !pcm.length) reject(new Error('No audio to transcribe.'));
          else resolve(pcm);
        } catch (e) { reject(new Error('Could not decode that recording.')); }
      }
      function fail() {
        if (settled) return; settled = true;
        closeCtx();
        reject(new Error('Could not decode that recording.'));
      }
      try {
        readBlobArrayBuffer(blob).then(function (ab) {
          try {
            var p = ctx.decodeAudioData(ab, done, fail);
            if (p && p.then) p.then(done, fail);
          } catch (e) { fail(); }
        }).catch(fail);
      } catch (e) { fail(); }
    });
  }

  function Engine() {
    this.worker = null;
    this.ready = null;
    this._readyResolve = null;
    this._readyReject = null;
    this.seq = 0;
    this.loaded = {};
    this.loading = {};
    this.progress = {};
    this.fileWait = {};
    this.startWait = {};
    this.finishWait = {};
    this.live = null;
    this._lastError = null;
  }

  Engine.prototype._init = function () {
    var self = this;
    if (this.ready) return this.ready;
    if (!supported()) return Promise.reject(new Error('On-device speech recognition is not supported in this browser.'));
    var ready = new Promise(function (resolve, reject) {
      self._readyResolve = resolve;
      self._readyReject = reject;
    });
    this.ready = ready;
    ready.catch(function () {});
    try {
      var worker = new Worker('/features/tinyasr_worker.js');
      this.worker = worker;
      worker.onmessage = function (ev) { self._onMessage(ev.data || {}); };
      worker.onerror = function (ev) {
        if (ev && typeof ev.preventDefault === 'function') { try { ev.preventDefault(); } catch (e) {} }
        var err = new Error('On-device speech worker failed' + (ev && ev.message ? ': ' + ev.message : ''));
        self._failAll(err);
      };
      worker.onmessageerror = function () {
        self._failAll(new Error('On-device speech worker sent an unreadable message.'));
      };
      worker.postMessage({ type: 'init' });
    } catch (e) {
      this._failAll(e);
    }
    return ready;
  };

  Engine.prototype._failAll = function (err) {
    this._lastError = err;
    var oldWorker = this.worker;
    var readyReject = this._readyReject;
    var live = this.live;
    var startWait = this.startWait, finishWait = this.finishWait;
    var fileWait = this.fileWait, loading = this.loading;
    // Drop every reference to the failed worker so the next call starts cleanly.
    this.worker = null;
    this.ready = null;
    this._readyResolve = null;
    this._readyReject = null;
    this.loaded = {};
    this.loading = {};
    this.progress = {};
    this.startWait = {};
    this.finishWait = {};
    this.fileWait = {};
    this.live = null;
    if (oldWorker) {
      try { oldWorker.onmessage = null; oldWorker.onerror = null; oldWorker.onmessageerror = null; } catch (e) {}
      try { oldWorker.terminate(); } catch (e) {}
    }
    if (live) { live.closed = true; live._ended = true; }
    var k;
    for (k in startWait) { if (startWait[k]) { try { startWait[k].reject(err); } catch (e) {} } }
    for (k in finishWait) { if (finishWait[k]) { try { finishWait[k].reject(err); } catch (e) {} } }
    for (k in fileWait) { if (fileWait[k]) { try { fileWait[k].reject(err); } catch (e) {} } }
    for (k in loading) { if (loading[k]) { try { loading[k].reject(err); } catch (e) {} } }
    if (readyReject) { try { readyReject(err); } catch (e) {} }
    if (live && live.onError) { try { live.onError(err); } catch (e) {} }
  };

  Engine.prototype._onMessage = function (m) {
    if (m.type === 'ready') {
      if (this._readyResolve) {
        var res = this._readyResolve;
        this._readyResolve = null; this._readyReject = null;
        res();
      }
      return;
    }
    if (m.type === 'progress') {
      var cbs = this.progress[m.file] || [];
      for (var i = 0; i < cbs.length; i++) {
        try { cbs[i]({ loaded: Number(m.loaded) || 0, total: Number(m.total) || 0 }); } catch (e) {}
      }
      return;
    }
    if (m.type === 'loaded') {
      this.loaded[m.file] = true;
      var loading = this.loading[m.file];
      delete this.loading[m.file];
      delete this.progress[m.file];
      if (loading) loading.resolve();
      return;
    }
    if (m.type === 'started') {
      var sw = this.startWait[m.id];
      delete this.startWait[m.id];
      if (sw) sw.resolve();
      return;
    }
    if (m.type === 'events') {
      var live = this.live;
      if (!live || live.id !== m.id || live.closed) return;
      this._applyEvents(live, m.ev || []);
      if (live.onUpdate) {
        try { live.onUpdate(this._liveState(live)); } catch (e) {}
      }
      return;
    }
    if (m.type === 'stopped') {
      var fin = this.finishWait[m.id];
      delete this.finishWait[m.id];
      var lv = this.live;
      if (lv && lv.id === m.id) {
        lv.closed = true;
        lv._ended = true;
        this.live = null;
        var text = wordsText(lv.committed);
        var audioSec = lv.audioSamples / 16000;
        var finishSec = lv._stopAt ? Math.max(0, (performance.now() - lv._stopAt) / 1000) : 0;
        if (fin) fin.resolve({
          ok: true, text: text, committed: text, tentative: '',
          words: lv.committed, audio_sec: audioSec, finish_sec: finishSec
        });
      } else if (fin) {
        // The session was superseded/cancelled before this reply arrived.
        fin.resolve({
          ok: false, text: '', committed: '', tentative: '', words: [],
          audio_sec: 0, finish_sec: 0, cancelled: true
        });
      }
      return;
    }
    if (m.type === 'result') {
      var fw = this.fileWait[m.id];
      delete this.fileWait[m.id];
      if (fw) fw.resolve(m);
      return;
    }
    if (m.type === 'error') {
      var err = new Error(m.text || 'On-device speech recognition failed.');
      if (m.kind === 'init') { this._failAll(err); return; }
      if (m.kind === 'model') {
        if (m.file && this.loading[m.file]) {
          var le = this.loading[m.file];
          delete this.loading[m.file];
          delete this.progress[m.file];
          try { le.reject(err); } catch (e) {}
        }
        return;
      }
      if (m.kind === 'file') {
        var fwErr = this.fileWait[m.id];
        if (fwErr) {
          delete this.fileWait[m.id];
          try { fwErr.reject(err); } catch (e) {}
        }
        return;
      }
      if (m.kind === 'start') {
        var swErr = this.startWait[m.id];
        if (swErr) {
          delete this.startWait[m.id];
          try { swErr.reject(err); } catch (e) {}
        }
        var sl = this.live;
        if (sl && sl.id === m.id) {
          sl.closed = true; sl._ended = true;
          this.live = null;
        }
        return;
      }
      if (m.kind === 'audio' || m.kind === 'stop' || m.kind === 'cancel') {
        if (m.kind === 'stop' && this.finishWait[m.id]) {
          var finErr = this.finishWait[m.id];
          delete this.finishWait[m.id];
          try { finErr.reject(err); } catch (e) {}
        }
        var lvErr = this.live;
        if (lvErr && lvErr.id === m.id) {
          if (m.kind === 'stop' || m.kind === 'cancel') {
            lvErr.closed = true; lvErr._ended = true;
            this.live = null;
          }
          if (lvErr.onError) { try { lvErr.onError(err); } catch (e) {} }
        }
        return;
      }
      this._failAll(err);
    }
  };

  Engine.prototype._applyEvents = function (live, evs) {
    for (var i = 0; i < evs.length; i++) {
      var e = evs[i] || {};
      if (e.type === 'commit') {
        live.committed = live.committed.concat(e.words || []);
        live.tentativeWords = [];
      } else if (e.type === 'replace') {
        live.committed = (e.words || []).slice();
        live.tentativeWords = [];
      } else if (e.type === 'partial') {
        live.tentativeWords = (e.open || []).concat(e.tail || []);
      }
    }
  };

  Engine.prototype._liveState = function (live) {
    var committed = wordsText(live.committed);
    var tentative = wordsText(live.tentativeWords);
    return { committed: committed, tentative: tentative, audio_sec: live.audioSamples / 16000 };
  };

  Engine.prototype.loadModel = function (file, onProgress) {
    var self = this;
    if (this.loaded[file]) return Promise.resolve();
    if (this.loading[file]) {
      if (typeof onProgress === 'function') {
        if (!this.progress[file]) this.progress[file] = [];
        this.progress[file].push(onProgress);
      }
      return this.loading[file].promise;
    }
    var entry = {};
    entry.promise = new Promise(function (resolve, reject) { entry.resolve = resolve; entry.reject = reject; });
    this.loading[file] = entry;
    this.progress[file] = typeof onProgress === 'function' ? [onProgress] : [];
    this._init().then(function () {
      if (self.loading[file] !== entry) return;
      if (self.loaded[file]) {
        delete self.loading[file];
        delete self.progress[file];
        entry.resolve();
        return;
      }
      try {
        self.worker.postMessage({ type: 'model', file: file });
      } catch (err) {
        if (self.loading[file] === entry) {
          delete self.loading[file];
          delete self.progress[file];
        }
        entry.reject(err);
      }
    }).catch(function (err) {
      if (self.loading[file] === entry) {
        delete self.loading[file];
        delete self.progress[file];
      }
      entry.reject(err);
    });
    return entry.promise;
  };

  Engine.prototype.preload = function (lang, onProgress) {
    var self = this;
    var code = languageCode(lang);
    var file = MODEL_BY_LANG[code] || MODEL_BY_LANG.en;
    return this._init().then(function () { return self.loadModel(file, onProgress); });
  };

  Engine.prototype.startLive = function (lang, opts) {
    opts = opts || {};
    var self = this;
    var code = languageCode(lang);
    var file = MODEL_BY_LANG[code] || MODEL_BY_LANG.en;
    function status(msg) { if (opts.onStatus) { try { opts.onStatus(msg); } catch (e) {} } }
    if (!this.loaded[file]) status('Preparing on-device speech model…');
    else status('Listening on-device…');
    return this.loadModel(file, function (p) {
      if (opts.onProgress) { try { opts.onProgress(p); } catch (e) {} }
    }).then(function () {
      return self._init();
    }).then(function () {
      if (self.live) { try { self.live.cancel(); } catch (e) {} }
      var id = ++self.seq;
      var session = {
        id: id, lang: code, file: file, closed: false, _ended: false,
        committed: [], tentativeWords: [], audioSamples: 0, _stopAt: 0,
        onUpdate: opts.onUpdate || null,
        onError: opts.onError || null,
        push: function (pcm) {
          if (session.closed || session._ended || !pcm || !pcm.length) return;
          var arr = pcm instanceof Float32Array ? pcm : new Float32Array(pcm);
          if (!arr.length) return;
          var copy = new Float32Array(arr.length);
          copy.set(arr);
          session.audioSamples += copy.length;
          if (!self.worker) {
            session.closed = true; session._ended = true;
            if (self.live && self.live.id === id) self.live = null;
            if (session.onError) { try { session.onError(new Error('On-device speech worker is not available.')); } catch (e) {} }
            return;
          }
          try {
            self.worker.postMessage({ type: 'audio', id: id, x: copy }, [copy.buffer]);
          } catch (e) {
            session.closed = true; session._ended = true;
            if (self.live && self.live.id === id) self.live = null;
            if (session.onError) { try { session.onError(e); } catch (e2) {} }
          }
        },
        finish: function () {
          if (session._finishPromise) return session._finishPromise;
          if (session.closed) {
            session._finishPromise = Promise.resolve({
              ok: false, text: '', committed: '', tentative: '', words: [],
              audio_sec: session.audioSamples / 16000, finish_sec: 0, cancelled: true
            });
            return session._finishPromise;
          }
          session._ended = true;
          session._stopAt = performance.now();
          session._finishPromise = new Promise(function (resolve, reject) {
            if (!self.worker) {
              session.closed = true;
              reject(new Error('On-device speech worker is not available.'));
              return;
            }
            self.finishWait[id] = { resolve: resolve, reject: reject };
            try {
              self.worker.postMessage({ type: 'stop', id: id });
            } catch (e) {
              delete self.finishWait[id];
              session.closed = true;
              reject(e);
            }
          });
          return session._finishPromise;
        },
        cancel: function () {
          if (session.closed) return;
          session._ended = true;
          session.closed = true;
          if (self.live && self.live.id === id) self.live = null;
          var pendingFinish = self.finishWait[id];
          if (pendingFinish) {
            delete self.finishWait[id];
            try {
              pendingFinish.resolve({
                ok: false, text: '', committed: '', tentative: '', words: [],
                audio_sec: session.audioSamples / 16000, finish_sec: 0, cancelled: true
              });
            } catch (e) {}
          }
          if (self.worker) { try { self.worker.postMessage({ type: 'cancel', id: id }); } catch (e) {} }
        }
      };
      self.live = session;
      var started = new Promise(function (resolve, reject) {
        if (!self.worker) {
          session.closed = true; session._ended = true;
          if (self.live && self.live.id === id) self.live = null;
          reject(new Error('On-device speech worker is not available.'));
          return;
        }
        self.startWait[id] = { resolve: resolve, reject: reject };
        try {
          self.worker.postMessage({
            type: 'start', id: id, file: file, lang: code, beam: opts.beam || 1
          });
        } catch (e) {
          delete self.startWait[id];
          session.closed = true; session._ended = true;
          if (self.live && self.live.id === id) self.live = null;
          reject(e);
        }
      });
      return started.then(function () {
        status('Listening on-device…');
        return session;
      });
    });
  };

  Engine.prototype._fileFromPcm = function (pcm, lang, file, opts) {
    var self = this;
    opts = opts || {};
    var code = languageCode(lang);
    if (!pcm || !pcm.length) return Promise.reject(new Error('No audio to transcribe.'));
    return this.loadModel(file, function (p) {
      if (opts.onProgress) { try { opts.onProgress(p); } catch (e) {} }
    }).then(function () {
      return self._init();
    }).then(function () {
      var id = ++self.seq;
      return new Promise(function (resolve, reject) {
        if (!self.worker) { reject(new Error('On-device speech worker is not available.')); return; }
        self.fileWait[id] = { resolve: resolve, reject: reject };
        try {
          self.worker.postMessage({
            type: 'file', id: id, file: file, lang: code, beam: opts.beam || 4, x: pcm
          }, [pcm.buffer]);
        } catch (e) {
          delete self.fileWait[id];
          reject(e);
        }
      });
    }).then(function (r) {
      return {
        ok: true, text: String(r.text || ''), words: r.words || [],
        language: r.lang || code, duration_sec: Number(r.duration) || 0,
        secs: Number(r.secs) || 0, provider: 'tinyasr',
        model: 'TelegramMessenger/TinyASR', device: 'browser'
      };
    });
  };

  Engine.prototype.transcribeBlob = function (blob, lang, opts) {
    var self = this;
    var code = languageCode(lang);
    var file = MODEL_BY_LANG[code] || MODEL_BY_LANG.en;
    return decodeBlobToPcm(blob).then(function (pcm) {
      return self._fileFromPcm(pcm, code, file, opts);
    });
  };

  Engine.prototype.transcribePcm = function (pcm, lang, opts) {
    var code = languageCode(lang);
    var file = MODEL_BY_LANG[code] || MODEL_BY_LANG.en;
    var arr = pcm instanceof Float32Array ? pcm.slice() : new Float32Array(pcm || []);
    return this._fileFromPcm(arr, code, file, opts);
  };

  var engine = new Engine();

  function apiPreload(lang, onProgress) {
    var code = languageCode(lang);
    var file = MODEL_BY_LANG[code] || MODEL_BY_LANG.en;
    return engine._init().then(function () { return engine.loadModel(file, onProgress); });
  }

  window.ZivoTinyASR = {
    supported: supported,
    languageCode: languageCode,
    warm: function () { return engine._init().then(function () {}); },
    preload: apiPreload,
    startLive: function (lang, opts) { return engine.startLive(lang, opts); },
    transcribeBlob: function (blob, lang, opts) { return engine.transcribeBlob(blob, lang, opts); },
    transcribePcm: function (pcm, lang, opts) { return engine.transcribePcm(pcm, lang, opts); },
    resampleTo16k: function (pcm, inputRate) {
      if (!inputRate || inputRate === 16000) return pcm instanceof Float32Array ? pcm : new Float32Array(pcm || []);
      var ratio = inputRate / 16000, outLen = Math.floor(pcm.length / ratio), out = new Float32Array(outLen);
      if (ratio > 1) {
        for (var i = 0; i < outLen; i++) {
          var start = Math.floor(i * ratio), end = Math.min(pcm.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
          var sum = 0; for (var j = start; j < end; j++) sum += pcm[j];
          out[i] = sum / (end - start);
        }
      } else {
        for (var k = 0; k < outLen; k++) {
          var pos = k * ratio, i0 = Math.floor(pos), frac = pos - i0;
          var a = pcm[i0], b = i0 + 1 < pcm.length ? pcm[i0 + 1] : a;
          out[k] = a + (b - a) * frac;
        }
      }
      return out;
    },
    _engine: engine
  };

  function autoWarm() {
    var lang = 'en';
    try {
      if (typeof navigator !== 'undefined') {
        if (navigator.onLine === false) return Promise.resolve();
        var conn = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
        if (conn && (conn.saveData || /(^|-)2g$/.test(String(conn.effectiveType || '')))) return Promise.resolve();
      }
    } catch (e) {}
    try { if (typeof window.tinyVoiceLang === 'function') lang = window.tinyVoiceLang(); } catch (e) {}
    return apiPreload(lang).catch(function () {});
  }

  // Start fetching the tiny WASM loader + VAD and preload the preferred speech
  // pack early so first use is fast, silent and a one-time download.
  try {
    if (supported() && document.readyState === 'complete') setTimeout(autoWarm, 600);
    else if (supported()) window.addEventListener('load', function () { setTimeout(autoWarm, 600); }, { once: true });
  } catch (e) {}
})();
