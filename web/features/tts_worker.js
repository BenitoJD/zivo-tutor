/* On-device NeuTTS Mini 1 voice worker (browser client).
 *
 * Loads the WebAssembly build of the NeuTTS engine (/vendor/neutts/neutts-web.mjs),
 * the two Q8_0 GGUF files served from this origin, and a voice .mtv file, then
 * returns 24 kHz mono Float32 PCM for the text it is sent. No server TTS API and
 * no upload: text stays in this worker.
 */
const ENGINE_URL = '/vendor/neutts/neutts-web.mjs';
const MODEL_BASE = '/vendor/neutts/models/';
const VOICE_BASE = '/vendor/neutts/voices/';
const MODEL_BYTES = 54083840 + 24452704;
// Device-wide persistent cache (origin scoped, not account scoped). Model and voice
// assets stay available across page reloads, sign-outs and account switches.
const MODEL_CACHE = 'zivo-tts-model-v1';
const VOICES = {
  arthur: { lang: 'en', said: 'People look, but no one ever finds it.' },
  nora: { lang: 'en', said: 'The cell is the basic unit of all living things, and all organisms are' },
  javier: { lang: 'es', said: 'Calificó de «habladuría política y boberías»' },
  valeria: { lang: 'es', said: 'cella, que quiere decir cuarto pequeño.' },
};

let engine = null;
let loading = null;
let currentVoice = '';
let audioSink = null;
const loadedVoices = new Set();
const canceled = new Set();
const yieldTurn = () => new Promise((resolve) => setTimeout(resolve, 0));

const post = (msg, transfer) => self.postMessage(msg, transfer || []);
const call = (name, types, args) => engine.ccall(name, 'number', types, args);
const fail = () => {
  let message = '';
  try { message = engine.ccall('w_error', 'string', [], []); } catch (e) {}
  throw new Error(message || 'the on-device voice engine failed');
};
const status = (phase, text) => post({ type: 'status', phase, text });

async function openModelCache() {
  try {
    if (typeof caches !== 'undefined' && caches && typeof caches.open === 'function') {
      return await caches.open(MODEL_CACHE);
    }
  } catch (e) {}
  return null;
}

async function pruneOldModelCaches() {
  try {
    if (typeof caches === 'undefined' || !caches || typeof caches.keys !== 'function') return;
    const names = await caches.keys();
    for (const name of names) {
      if (name.indexOf('zivo-tts-model-') === 0 && name !== MODEL_CACHE) {
        try { await caches.delete(name); } catch (e) {}
      }
    }
  } catch (e) {}
}

async function readCachedBytes(cache, url, label, onProgress) {
  if (!cache) return null;
  try {
    const hit = await cache.match(url);
    if (!hit) return null;
    const total = Number(hit.headers.get('content-length') || 0);
    const buf = new Uint8Array(await hit.arrayBuffer());
    if (!buf.length) {
      try { await cache.delete(url); } catch (e) {}
      return null;
    }
    if (total && buf.length !== total) {
      try { await cache.delete(url); } catch (e) {}
      return null;
    }
    if (onProgress) onProgress(buf.length, total || buf.length, true);
    return buf;
  } catch (e) {
    return null;
  }
}

async function fetchBytes(url, label, onProgress) {
  const cache = await openModelCache();
  const cached = await readCachedBytes(cache, url, label, onProgress);
  if (cached) return cached;
  const res = await fetch(url, { cache: 'force-cache' });
  if (!res.ok) throw new Error('Could not download ' + label + ' (HTTP ' + res.status + ')');
  const total = Number(res.headers.get('content-length') || 0);
  let put = null;
  if (cache && res.ok && typeof res.clone === 'function') {
    try { put = cache.put(url, res.clone()).catch(function () {}); } catch (e) { put = null; }
  }
  let out;
  if (!res.body || typeof res.body.getReader !== 'function') {
    const buf = new Uint8Array(await res.arrayBuffer());
    if (onProgress) onProgress(buf.length, total || buf.length, false);
    out = buf;
  } else {
    const reader = res.body.getReader();
    const chunks = [];
    let got = 0, lastPost = 0;
    for (;;) {
      const step = await reader.read();
      if (step.done) break;
      const value = step.value;
      chunks.push(value);
      got += value.length;
      const now = Date.now();
      if (onProgress && (now - lastPost > 120 || (total && got === total))) {
        lastPost = now;
        onProgress(got, total, false);
      }
    }
    if (total && got < total) {
      if (put) { try { await cache.delete(url); } catch (e) {} }
      throw new Error('The download of ' + label + ' stopped early. Try again.');
    }
    out = new Uint8Array(got);
    let at = 0;
    for (const c of chunks) { out.set(c, at); at += c.length; }
    if (onProgress) onProgress(got, total || got, false);
  }
  if (put) { try { await put; } catch (e) {} }
  return out;
}

async function loadEngine() {
  if (engine) return engine;
  if (loading) return loading;
  loading = (async () => {
    status('loading', 'Starting the on-device voice…');
    await pruneOldModelCaches();
    const mod = await import(ENGINE_URL);
    const createEngine = mod.default;
    const eng = await createEngine({ onAudio: (pcm) => (audioSink ? audioSink(pcm) : undefined) });
    engine = eng;
    let loaded = 0;
    const onPart = (file) => (got, total, cached) => post({
      type: 'progress',
      file,
      loaded: loaded + got,
      total: MODEL_BYTES,
      fileTotal: total || 0,
      cached: !!cached,
    });
    const backbone = await fetchBytes(MODEL_BASE + 'neutts-backbone-q8_0.gguf', 'the voice model', onPart('backbone'));
    loaded += backbone.length;
    eng.FS.writeFile('/b.gguf', backbone, { canOwn: true });
    const decoder = await fetchBytes(MODEL_BASE + 'neutts-decoder-q8_0.gguf', 'the audio decoder', onPart('decoder'));
    loaded += decoder.length;
    eng.FS.writeFile('/d.gguf', decoder, { canOwn: true });
    status('loading', 'Opening the on-device voice model…');
    if (call('w_open', ['string', 'string'], ['/b.gguf', '/d.gguf'])) fail();
    try { eng.FS.unlink('/b.gguf'); } catch (e) {}
    try { eng.FS.unlink('/d.gguf'); } catch (e) {}
    status('ready', 'On-device voice ready.');
    return eng;
  })().catch((err) => {
    engine = null;
    loading = null;
    currentVoice = '';
    throw err;
  });
  return loading;
}

async function useVoice(voice) {
  if (!VOICES[voice]) throw new Error('No on-device voice named ' + voice);
  const meta = VOICES[voice];
  if (currentVoice === voice) return;
  if (!loadedVoices.has(voice)) {
    const bytes = await fetchBytes(VOICE_BASE + voice + '.mtv', 'the ' + voice + ' voice');
    engine.FS.writeFile('/' + voice + '.mtv', bytes, { canOwn: true });
    loadedVoices.add(voice);
  }
  if (call('w_voice', ['string', 'string', 'string'], ['/' + voice + '.mtv', meta.said, meta.lang])) fail();
  currentVoice = voice;
}

async function synthesize(job) {
  await loadEngine();
  await useVoice(job.voice);
  const chunks = [];
  audioSink = (pcm) => {
    if (pcm && pcm.length) chunks.push(pcm.slice ? pcm.slice() : new Float32Array(pcm));
    return true;
  };
  try {
    const lang = job.lang || VOICES[job.voice].lang || 'en';
    const seed = (job.seed >>> 0) || 42;
    const parts = job.parts || [];
    for (let pi = 0; pi < parts.length; pi++) {
      const text = String(parts[pi] || '').trim();
      if (!text) continue;
      if (chunks.length) chunks.push(new Float32Array(Math.round(24000 * 0.12)));
      if (call('w_speak', ['string', 'string', 'number'], [text, lang, seed]) < 0) fail();
    }
  } finally {
    audioSink = null;
  }
  let total = 0;
  for (const c of chunks) total += c.length;
  if (!total) throw new Error('The voice engine returned no audio.');
  const out = new Float32Array(total);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.length; }
  return out;
}

async function synthesizeStream(job) {
  await loadEngine();
  await useVoice(job.voice);
  const id = job.id;
  const lang = job.lang || VOICES[job.voice].lang || 'en';
  const seed = (job.seed >>> 0) || 42;
  const parts = job.parts || [];
  for (let pi = 0; pi < parts.length; pi++) {
    if (canceled.has(id)) break;
    const text = String(parts[pi] || '').trim();
    if (!text) {
      post({ type: 'part_done', id, part: pi, samples: 0 });
      continue;
    }
    let samples = 0;
    audioSink = (pcm) => {
      if (canceled.has(id)) return false;
      if (pcm && pcm.length) {
        const chunk = pcm instanceof Float32Array ? pcm : new Float32Array(pcm);
        samples += chunk.length;
        post({ type: 'pcm', id, part: pi, pcm: chunk, sampleRate: 24000 }, [chunk.buffer]);
      }
      return true;
    };
    let rc;
    try {
      rc = call('w_speak', ['string', 'string', 'number'], [text, lang, seed]);
    } finally {
      audioSink = null;
    }
    if (rc < 0) {
      if (canceled.has(id)) break;
      fail();
    }
    post({ type: 'part_done', id, part: pi, samples });
    await yieldTurn();
  }
}

let chain = Promise.resolve();
self.onmessage = (event) => {
  const data = event.data || {};
  const id = data.id;
  if (data.job === 'cancel') {
    if (id !== undefined && id !== null) canceled.add(Number(id));
    return;
  }
  if (data.job === 'warmup') {
    chain = chain.then(() => loadEngine()).then(
      () => post({ type: 'done', id }),
      (err) => post({ type: 'error', id, message: (err && err.message) || String(err) })
    );
    return;
  }
  if (data.job === 'speak') {
    chain = chain.then(async () => {
      if (canceled.has(id)) return;
      try {
        const pcm = await synthesize(data);
        post({ type: 'audio', id, pcm, sampleRate: 24000 }, [pcm.buffer]);
      } catch (err) {
        post({ type: 'error', id, message: (err && err.message) || String(err) });
      } finally {
        canceled.delete(id);
      }
    });
    return;
  }
  if (data.job === 'stream') {
    chain = chain.then(async () => {
      if (canceled.has(id)) { canceled.delete(id); return; }
      try {
        await synthesizeStream(data);
        post({ type: 'done', id });
      } catch (err) {
        post({ type: 'error', id, message: (err && err.message) || String(err) });
      } finally {
        canceled.delete(id);
      }
    });
    return;
  }
  post({ type: 'error', id, message: 'Unknown voice job.' });
};
