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

const post = (msg, transfer) => self.postMessage(msg, transfer || []);
const call = (name, types, args) => engine.ccall(name, 'number', types, args);
const fail = () => {
  let message = '';
  try { message = engine.ccall('w_error', 'string', [], []); } catch (e) {}
  throw new Error(message || 'the on-device voice engine failed');
};
const status = (phase, text) => post({ type: 'status', phase, text });

async function fetchBytes(url, label, onProgress) {
  const res = await fetch(url);
  if (!res.ok) throw new Error('Could not download ' + label + ' (HTTP ' + res.status + ')');
  const total = Number(res.headers.get('content-length') || 0);
  if (!res.body || typeof res.body.getReader !== 'function') {
    const buf = new Uint8Array(await res.arrayBuffer());
    if (onProgress) onProgress(buf.length, total || buf.length);
    return buf;
  }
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
      onProgress(got, total);
    }
  }
  if (total && got < total) throw new Error('The download of ' + label + ' stopped early. Try again.');
  const out = new Uint8Array(got);
  let at = 0;
  for (const c of chunks) { out.set(c, at); at += c.length; }
  if (onProgress) onProgress(got, total || got);
  return out;
}

async function loadEngine() {
  if (engine) return engine;
  if (loading) return loading;
  loading = (async () => {
    status('loading', 'Starting the on-device voice…');
    const mod = await import(ENGINE_URL);
    const createEngine = mod.default;
    const eng = await createEngine({ onAudio: (pcm) => { if (audioSink) audioSink(pcm); } });
    engine = eng;
    let loaded = 0;
    const onPart = (file) => (got, total) => post({
      type: 'progress',
      file,
      loaded: loaded + got,
      total: MODEL_BYTES,
      fileTotal: total || 0,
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
  };
  try {
    const lang = job.lang || VOICES[job.voice].lang || 'en';
    const seed = (job.seed >>> 0) || 42;
    for (const part of (job.parts || [])) {
      const text = String(part || '').trim();
      if (!text) continue;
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

let chain = Promise.resolve();
self.onmessage = (event) => {
  const data = event.data || {};
  const id = data.id;
  if (data.job === 'warmup') {
    chain = chain.then(() => loadEngine()).then(
      () => post({ type: 'done', id }),
      (err) => post({ type: 'error', id, message: (err && err.message) || String(err) })
    );
    return;
  }
  if (data.job === 'speak') {
    chain = chain.then(async () => {
      try {
        const pcm = await synthesize(data);
        post({ type: 'audio', id, pcm, sampleRate: 24000 }, [pcm.buffer]);
      } catch (err) {
        post({ type: 'error', id, message: (err && err.message) || String(err) });
      }
    });
    return;
  }
  post({ type: 'error', id, message: 'Unknown voice job.' });
};
