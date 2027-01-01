/* Zivo client-side TinyASR worker (single-thread WebAssembly build).
 * All audio recognition happens in the browser; no audio leaves the page.
 * Protocol:
 *   main -> worker: {type:'init'}
 *   worker -> main: {type:'ready'} | {type:'error', kind:'init', text}
 *   main -> worker: {type:'model', file}
 *   worker -> main: {type:'progress', file, loaded, total} ... {type:'loaded', file}
 *   main -> worker: {type:'start', id, file, lang, beam} -> {type:'started', id}
 *   main -> worker: {type:'audio', id, x:Float32Array} -> {type:'events', id, ev:[...]}
 *   main -> worker: {type:'stop', id} -> {type:'events', id, ev, final} + {type:'stopped', id}
 *   main -> worker: {type:'cancel', id} -> {type:'stopped', id}
 *   main -> worker: {type:'file', id, file, lang, beam, x:Float32Array}
 *   worker -> main: {type:'result', id, text, words, lang, duration}
 */
'use strict';

var x = null, MEM = null;
var models = {};
var vad = null, para = null;
var S = 0, SID = null, M = 0;
var ASSET = '/api/tinyasr/asset?name=';
var ASSET_VERSION = '20261230';
function assetUrl(name) { return ASSET + encodeURIComponent(name) + '&v=' + ASSET_VERSION; }

function mem() { return new Uint8Array(MEM.buffer); }
function str(p) {
  if (!p) return null;
  var m = mem(), e = p;
  while (m[e]) e++;
  return new TextDecoder().decode(m.slice(p, e));
}
function put(b) {
  var p = x.tinyasr_alloc(b.length);
  mem().set(b, p);
  return [p, b.length];
}
function cstr(s) {
  return put(new TextEncoder().encode(s + '\0'));
}
function free(a) { x.tinyasr_dealloc(a[0], a[1]); }
function withPcm(a, f) {
  var p = x.tinyasr_alloc(a.length * 4);
  new Float32Array(MEM.buffer, p, a.length).set(a);
  try { return f(p); } finally { x.tinyasr_dealloc(p, a.length * 4); }
}
function joinWords(words) {
  var out = '';
  for (var i = 0; i < words.length; i++) {
    var w = words[i] || {};
    var t = String(w.text != null ? w.text : (w.word != null ? w.word : ''));
    if (!t) continue;
    if (out && !w.join) out += ' ';
    out += t;
  }
  return out.replace(/[ \t]+\n/g, '\n').trim();
}
function loadModelData(file, buf) {
  if (models[file]) return;
  const a = put(new Uint8Array(buf)), v = put(vad), err = x.tinyasr_alloc(256);
  const m = x.tinyasr_load(a[0], a[1], v[0], v[1], err, 256);
  free(a); free(v);
  const e = str(err);
  x.tinyasr_dealloc(err, 256);
  if (!m) throw new Error(e || ('could not load ' + file));
  if (para) {
    const pb = put(para), pe = x.tinyasr_alloc(256);
    x.tinyasr_set_para(m, pb[0], pb[1], pe, 256);
    free(pb); x.tinyasr_dealloc(pe, 256);
  }
  models[file] = m;
}
function create(make, lang) {
  const l = cstr(lang || ''), err = x.tinyasr_alloc(512);
  mem()[err] = 0;
  const p = make(l[0], err, 512), e = str(err);
  free(l); x.tinyasr_dealloc(err, 512);
  if (!p) throw new Error(e || 'could not start recognition');
  return p;
}
function newSession(model, lang, beam) {
  return create(function (l, err, n) {
    return x.tinyasr_session_new(model, l, x.tinyasr_clock(), beam || 1, 0, err, n);
  }, lang);
}
function finishSession() {
  if (!S) return [];
  var s = S;
  S = 0;
  try {
    var raw = x.tinyasr_session_finish(s);
    // Returned JSON strings are owned by the session, so decode before freeing it.
    return raw ? JSON.parse(str(raw)) : [];
  } finally {
    try { x.tinyasr_session_free(s); } catch (e) {}
  }
}
function cancelSession() {
  if (S) { var s = S; S = 0; try { x.tinyasr_session_free(s); } catch (e) {} }
}
function waitMs(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }
function fetchAssetBuffer(name, attempts) {
  attempts = attempts || 3;
  return fetch(assetUrl(name)).then(function (r) {
    if (!r.ok) {
      var e = new Error(name + ': HTTP ' + r.status);
      e.status = r.status;
      throw e;
    }
    return r.arrayBuffer();
  }).catch(function (err) {
    var status = err && err.status;
    if (attempts <= 1 || (status >= 400 && status < 500)) throw err;
    return waitMs(600 * (4 - attempts)).then(function () {
      return fetchAssetBuffer(name, attempts - 1);
    });
  });
}
function pickWasm() {
  return fetchAssetBuffer('tinyasr-relaxed.wasm', 3).then(function (rel) {
    var ok = false;
    try { ok = WebAssembly.validate(rel); } catch (e) { ok = false; }
    if (ok) return rel;
    return fetchAssetBuffer('tinyasr.wasm', 3);
  }, function () {
    // Missing/incompatible relaxed build or transient fetch failure: use the portable build.
    return fetchAssetBuffer('tinyasr.wasm', 3);
  });
}
function initWorker() {
  return pickWasm().then(function (wasm) {
    return Promise.all([
      fetchAssetBuffer('silero_vad.onnx', 3),
      fetchAssetBuffer('tinypar.tpar', 2).catch(function () { return null; })
    ]).then(function (arr) {
      vad = new Uint8Array(arr[0]);
      para = arr[1] ? new Uint8Array(arr[1]) : null;
      var mod = new WebAssembly.Module(new Uint8Array(wasm));
      x = new WebAssembly.Instance(mod, { env: { now: function () { return performance.now() / 1000; } } }).exports;
      MEM = x.memory;
    });
  });
}
var MODEL_CACHE = 'zivo-tinyasr-assets';
function cacheStore() {
  try {
    if (typeof caches !== 'undefined' && caches && typeof caches.open === 'function') return caches.open(MODEL_CACHE);
  } catch (e) {}
  return Promise.resolve(null);
}
function readCachedAsset(url, file) {
  return cacheStore().then(function (cache) {
    if (!cache) return null;
    return cache.match(url).then(function (hit) {
      if (!hit) return null;
      return hit.arrayBuffer().then(function (buf) {
        if (!buf.byteLength) return null;
        postMessage({ type: 'progress', file: file, loaded: buf.byteLength, total: buf.byteLength, cached: true });
        return buf;
      });
    }).catch(function () { return null; });
  }).catch(function () { return null; });
}
function storeAsset(url, res) {
  return cacheStore().then(function (cache) {
    if (!cache || !res || typeof res.clone !== 'function') return;
    try { return cache.put(url, res.clone()).catch(function () {}); } catch (e) {}
  }).catch(function () {});
}
function downloadModelOnce(file) {
  var url = assetUrl(file);
  return readCachedAsset(url, file).then(function (cached) {
    if (cached) return cached;
    return fetch(url).then(function (r) {
      if (!r.ok) throw new Error(file + ': HTTP ' + r.status);
      storeAsset(url, r);
      var total = Number(r.headers.get('content-length') || 0);
      if (r.body && r.body.getReader) {
        var rd = r.body.getReader(), parts = [], got = 0, last = 0;
        function pump() {
          return rd.read().then(function (res) {
            if (res.done) return;
            parts.push(res.value); got += res.value.length;
            if (got - last > 1048576 || (total && got >= total)) {
              last = got;
              postMessage({ type: 'progress', file: file, loaded: got, total: total || got });
            }
            return pump();
          });
        }
        return pump().then(function () {
          return new Blob(parts).arrayBuffer();
        }).then(function (buf) {
          postMessage({ type: 'progress', file: file, loaded: buf.byteLength, total: total || buf.byteLength });
          return buf;
        });
      }
      return r.arrayBuffer().then(function (buf) {
        postMessage({ type: 'progress', file: file, loaded: buf.byteLength, total: total || buf.byteLength });
        return buf;
      });
    });
  });
}
function loadModel(file, attempt) {
  attempt = attempt || 1;
  if (models[file]) {
    postMessage({ type: 'loaded', file: file });
    return Promise.resolve();
  }
  return downloadModelOnce(file).then(function (buf) {
    loadModelData(file, buf);
    postMessage({ type: 'loaded', file: file });
  }, function (err) {
    if (attempt >= 3) throw err;
    postMessage({ type: 'progress', file: file, loaded: 0, total: 0, retry: attempt });
    return waitMs(600 * attempt).then(function () { return loadModel(file, attempt + 1); });
  });
}
function handleFile(m) {
  var model = models[m.file];
  if (!model) throw new Error('model not loaded: ' + m.file);
  var t0 = performance.now();
  var f = create(function (l, err, n) {
    return x.tinyasr_file_new(model, l, m.beam || 4, err, n);
  }, m.lang);
  var words = [];
  function drain() {
    for (var r; (r = x.tinyasr_file_next(f));) {
      var ws = JSON.parse(str(r));
      if (Array.isArray(ws)) for (var i = 0; i < ws.length; i++) words.push(ws[i]);
    }
  }
  var result = null;
  try {
    for (var off = 0; off < m.x.length; off += 80000) {
      var ch = m.x.subarray(off, Math.min(off + 80000, m.x.length));
      withPcm(ch, function (p) { x.tinyasr_file_push(f, p, ch.length); });
      drain();
    }
    x.tinyasr_file_finish(f);
    drain();
    var lang = str(x.tinyasr_file_lang(f));
    result = {
      type: 'result', id: m.id, text: joinWords(words), words: words,
      lang: lang || m.lang, duration: m.x.length / 16000,
      secs: (performance.now() - t0) / 1000
    };
  } finally {
    try { if (f) x.tinyasr_file_free(f); } catch (e) {}
    f = 0;
  }
  postMessage(result);
}
onmessage = function (ev) {
  var m = ev.data || {};
  Promise.resolve().then(function () {
    if (m.type === 'init') {
      return initWorker().then(function () { postMessage({ type: 'ready' }); });
    }
    if (m.type === 'model') return loadModel(m.file);
    if (m.type === 'start') {
      cancelSession();
      SID = null;
      M = models[m.file];
      if (!M) throw new Error('model not loaded: ' + m.file);
      S = newSession(M, m.lang, m.beam || 1);
      SID = m.id;
      postMessage({ type: 'started', id: m.id });
      return;
    }
    if (m.type === 'audio') {
      if (!S || SID !== m.id || !m.x || !m.x.length) return;
      var raw = withPcm(m.x, function (p) { return x.tinyasr_session_push(S, p, m.x.length); });
      postMessage({ type: 'events', id: m.id, ev: JSON.parse(str(raw)) });
      return;
    }
    if (m.type === 'stop') {
      if (SID !== m.id) { postMessage({ type: 'stopped', id: m.id }); return; }
      var fin;
      try { fin = finishSession(); } finally { SID = null; }
      postMessage({ type: 'events', id: m.id, ev: fin, final: true });
      postMessage({ type: 'stopped', id: m.id });
      return;
    }
    if (m.type === 'cancel') {
      if (SID === m.id) { cancelSession(); SID = null; }
      postMessage({ type: 'stopped', id: m.id });
      return;
    }
    if (m.type === 'file') { handleFile(m); return; }
  }).catch(function (err) {
    postMessage({
      type: 'error', kind: m.type, id: m.id || null, file: m.file || null,
      text: String((err && err.message) || err)
    });
  });
};
