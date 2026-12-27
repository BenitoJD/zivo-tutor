// Shared CDP harness for Zivo browser QA scripts (test server on :8791, Chrome CDP on :9222).
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function connect(opts) {
  opts = opts || {};
  const tabs = await (await fetch(CDP + '/json/list')).json();
  const page = tabs.find(t => t.type === 'page') || tabs[0];
  if (!page) throw new Error('no CDP page target');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map();
  const errors = [], consoleErrors = [], net = [], netFail = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') {
      const d = m.params.exceptionDetails || {};
      errors.push((d.exception && (d.exception.description || d.exception.value)) || d.text || 'exception');
    }
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 300));
    if (m.method === 'Network.requestWillBeSent') {
      const r = m.params.request;
      if (!/^https?:/.test(r.url) || r.url.startsWith(APP)) net.push(r.method + ' ' + r.url.replace(APP, '').slice(0, 180) + ' ' + String(r.postData || '').slice(0, 300));
    }
    if (m.method === 'Network.responseReceived') {
      const r = m.params.response;
      if (r.url.startsWith(APP) && r.status >= 400) netFail.push(r.status + ' ' + r.url.replace(APP, '').slice(0, 180));
    }
    if (m.method === 'Network.loadingFailed' && !m.params.canceled) netFail.push('FAILED ' + String(m.params.errorText || '').slice(0, 120));
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + (r.exceptionDetails.exception && r.exceptionDetails.exception.description || JSON.stringify(r.exceptionDetails)).slice(0, 900));
    return r.result.value;
  };
  const waitFor = async (expr, ms = 8000, step = 70) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(step); } return false; };
  const OUT = opts.out || '/tmp/zivo_buttons_qa';
  fs.mkdirSync(OUT, { recursive: true });
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); const p = path.join(OUT, name + '.png'); fs.writeFileSync(p, Buffer.from(r.data, 'base64')); return p; };
  const viewport = async (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
  const waitReady = async (ms = 12000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      await sleep(100);
      try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string' && (await ev('typeof ZivoDocs')) === 'object') return true; } catch (e) {}
    }
    return false;
  };
  await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable'); await send('Network.enable');
  if (opts.viewport !== false) await viewport(opts.w || 1440, opts.h || 900);
  const load = async (theme = 'light', hash = '', extra = {}) => {
    try { if ((await ev('location.origin')) !== APP) { await send('Page.navigate', { url: APP + '/' }); await waitReady(); } } catch (e) {}
    const pre = Object.assign({ 'zivo-theme': theme, 'zivo-voice': 'on', 'zivo-hands-free': 'off', 'zivo-reading-prefs': JSON.stringify({ size: 'md', line_height: 'normal', letter_spacing: 'normal', word_spacing: 'normal', measure: 'standard', font: 'ui', contrast: false, reduce_motion: 'system' }) }, extra);
    for (const [k, v] of Object.entries(pre)) { if (v === null) await ev("localStorage.removeItem(" + JSON.stringify(k) + ")"); else await ev("localStorage.setItem(" + JSON.stringify(k) + "," + JSON.stringify(v) + ")"); }
    await ev("try{localStorage.removeItem('zivo-voice-speed')}catch(e){}");
    await send('Page.navigate', { url: APP + '/?qa=buttons' + hash });
    const ok = await waitReady();
    await sleep(450);
    return ok;
  };
  return { send, ev, waitFor, sleep, shot, viewport, load, waitReady, errors, consoleErrors, net, netFail, OUT, APP, close: () => ws.close() };
}
module.exports = { connect, sleep, APP, CDP };
