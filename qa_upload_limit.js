#!/usr/bin/env node
/* Upload limit QA (1 GB):
 *   - client validation rejects files over 1 GB with "File is too large (max 1 GB)." before any upload;
 *   - exactly 1 GB passes client validation and is sent as a raw binary request (filename + mime in the
 *     query string, Content-Type = mime, body = the File), not as base64 JSON;
 *   - a real raw upload through window.ZivoUpload reaches the server, extracts text and becomes ready;
 *   - the server answers 413 too_large immediately for a Content-Length above 1 GB without reading a body;
 *   - the legacy JSON base64 upload path still works for small files; zero console errors.
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222.
 */
const fs = require('fs');
const http = require('http');
const { URL } = require('url');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_upload_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const GB = 1024 * 1024 * 1024;

(async () => {
  try {
    const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
    if (!page) throw new Error('no CDP page');
    const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600)); return r.result ? r.result.value : undefined; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(OUT + '/' + name + '.png', Buffer.from(r.data, 'base64')); };
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };

    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
    await send('Page.navigate', { url: APP + '/?qa=upload' });
    for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} }
    await sleep(700);
    const hasApi = await ev("!!(window.ZivoUpload && window.ZivoUpload.addFiles && window.ZivoUpload.getState && window.ZivoUpload.clearAttachments)");
    check('upload widget exposes its public API on the page', hasApi === true, JSON.stringify({ hasApi }));

    // 1. A file one byte over 1 GB is rejected by client validation before any upload starts.
    const overErr = await ev("(async () => { window.ZivoUpload.clearAttachments(); window.__upCalls = []; window.__origFetchUp = window.__origFetchUp || window.fetch; window.fetch = function(u, o){ window.__upCalls.push(String(u)); return Promise.resolve(new Response('{}', { status: 500, headers: { 'Content-Type': 'application/json' } })); }; const fake = { name: '21 - James J. Preston - Cult.pdf', type: 'application/pdf', size: " + (GB + 1) + " }; const res = await window.ZivoUpload.addFiles([fake]); const st = window.ZivoUpload.getState(); return { items: st.items.map(i => ({ name: i.name, status: i.status, error: i.error, retryable: i.retryable })), calls: window.__upCalls.length, chipText: (document.querySelector('.zivo-upload-chip') || {}).textContent || '', uploading: st.uploading }; })()");
    check('a file over 1 GB is rejected client-side with "File is too large (max 1 GB)." and no request is sent',
      overErr && overErr.calls === 0 && overErr.items.length === 1 && overErr.items[0].status === 'error' && overErr.items[0].error === 'File is too large (max 1 GB).' && overErr.items[0].retryable === false && /File is too large \(max 1 GB\)\./.test(overErr.chipText) && overErr.uploading === false,
      JSON.stringify(overErr));

    // 2. Exactly 1 GB passes client validation and is sent raw (no base64/JSON).
    const atLimit = await ev("(async () => { window.ZivoUpload.clearAttachments(); window.__upCalls = []; const fake = { name: 'big-book.pdf', type: 'application/pdf', size: " + GB + " }; window.fetch = function(u, o){ window.__upCalls.push({ url: String(u), method: o && o.method, ctype: o && o.headers && o.headers['Content-Type'], bodyIsFile: !!(o && o.body === fake), bodyType: o && o.body ? Object.prototype.toString.call(o.body) : null }); return Promise.resolve(new Response(JSON.stringify({ ok: true, id: 'att-fake-big', filename: 'big-book.pdf', chars: 200000, preview: 'Big book preview', truncated: true, format: 'pdf' }), { status: 200, headers: { 'Content-Type': 'application/json' } })); }; await window.ZivoUpload.addFiles([fake]); const st = window.ZivoUpload.getState(); return { items: st.items.map(i => ({ name: i.name, status: i.status, id: i.id, chars: i.chars, error: i.error })), calls: window.__upCalls, chipText: (document.querySelector('.zivo-upload-chip') || {}).textContent || '' }; })()");
    const call = atLimit && atLimit.calls && atLimit.calls[0];
    check('a 1 GB file passes client validation and uploads as a raw binary request (not base64 JSON)',
      atLimit && atLimit.items.length === 1 && atLimit.items[0].status === 'ready' && atLimit.items[0].id === 'att-fake-big' && atLimit.items[0].chars === 200000 && atLimit.items[0].error === '' && atLimit.calls.length === 1 &&
      call.method === 'POST' && call.url === '/api/upload?filename=big-book.pdf&mime=application%2Fpdf' && call.ctype === 'application/pdf' && call.bodyIsFile === true && /200,000 chars/.test(atLimit.chipText),
      JSON.stringify({ items: atLimit && atLimit.items, calls: atLimit && atLimit.calls, chip: atLimit && atLimit.chipText }));

    // 3. Real raw upload through the widget reaches the server and extracts text.
    await ev("window.fetch = window.__origFetchUp; window.ZivoUpload.clearAttachments(); true");
    const real = await ev("(async () => { const file = new File(['The orbit word is QUARTZ-77.\\nSecond line for extraction.'], 'upload-limit.txt', { type: 'text/plain' }); await window.ZivoUpload.addFiles([file]); const st = window.ZivoUpload.getState(); return { items: st.items.map(i => ({ name: i.name, status: i.status, id: i.id, chars: i.chars, error: i.error, preview: i.preview })), chipText: (document.querySelector('.zivo-upload-chip') || {}).textContent || '' }; })()");
    await shot('upload-ready');
    check('real raw upload through the widget reaches the server, extracts text and shows chars',
      real && real.items.length === 1 && real.items[0].status === 'ready' && typeof real.items[0].id === 'string' && real.items[0].id.length >= 8 && real.items[0].chars > 40 && /QUARTZ-77/.test(real.items[0].preview || '') && /Uploading|chars/.test(real.chipText),
      JSON.stringify(real));

    // 4. Server rejects a Content-Length over 1 GB immediately with 413 without reading a body.
    const bigRes = await new Promise((resolve, reject) => {
      const u = new URL('/api/upload?filename=huge.pdf&mime=application%2Fpdf', APP);
      const req = http.request({ hostname: u.hostname, port: u.port, path: u.pathname + u.search, method: 'POST', headers: { 'Content-Type': 'application/pdf', 'Content-Length': String(GB + 1) } }, res => {
        let body = ''; res.on('data', c => { body += c; }); res.on('end', () => resolve({ status: res.statusCode, body }));
      });
      req.on('error', reject);
      req.setTimeout(8000, () => { req.destroy(new Error('timeout waiting for 413')); });
      req.flushHeaders();
    }).catch(e => ({ error: String(e && e.message || e) }));
    let bigJson = {}; try { bigJson = JSON.parse(bigRes.body || '{}'); } catch (e) {}
    check('server answers 413 too_large immediately for a Content-Length above 1 GB without waiting for a body',
      bigRes && bigRes.status === 413 && bigJson.ok === false && bigJson.error_code === 'too_large' && /1 GB/.test(bigJson.error || ''),
      JSON.stringify({ status: bigRes && bigRes.status, body: bigRes && (bigRes.body || '').slice(0, 180), err: bigRes && bigRes.error }));

    // 5. Legacy JSON upload path still works for small files.
    const legacy = await ev("(async () => { const res = await window.__origFetchUp('/api/upload', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filename: 'legacy.txt', mime: 'text/plain', b64: btoa('Legacy JSON upload works.') }) }); const j = await res.json().catch(() => ({})); return { status: res.status, ok: j.ok, chars: j.chars, format: j.format, bytes: j.bytes, preview: j.preview || '' }; })()");
    check('legacy base64 JSON upload still works for small files',
      legacy && legacy.status === 200 && legacy.ok === true && legacy.chars > 20 && legacy.format === 'txt' && /Legacy JSON upload works/.test(legacy.preview),
      JSON.stringify(legacy));

    check('no uncaught page exceptions or console errors across upload QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nUPLOAD SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('UPLOAD QA FATAL', e);
    process.exit(2);
  }
})();
