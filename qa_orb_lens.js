#!/usr/bin/env node
/* Flat Z orb visual QA: DPR 1/2/3, mobile reflow, backing resolution, reduced-motion stillness.
 * Requires Chrome with --remote-debugging-port=9222 and Zivo on http://127.0.0.1:8787.
 */
const fs = require('fs');
const crypto = require('crypto');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = process.env.ORB_QA_DIR || '/tmp/zivo_orb_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
async function main() {
  const tabs = await (await fetch(CDP + '/json/list')).json();
  const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = e => rej(new Error('ws error')); });
  let seq = 0; const pending = new Map();
  ws.onmessage = ev => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; } if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); } };
  const send = (method, params) => new Promise((res, rej) => { const id = ++seq; pending.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params: params || {} })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || 'evaluate error'); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false }); const buf = Buffer.from(r.data, 'base64'); const path = OUT + '/' + name; fs.writeFileSync(path, buf); return { path, hash: crypto.createHash('sha256').update(buf).digest('hex').slice(0, 16), size: buf.length }; };
  const load = async (label) => { await send('Page.navigate', { url: APP + '/' }); let ok = false; for (let i = 0; i < 80; i++) { await sleep(150); try { const s = await ev('({ready:document.readyState, mood:typeof state, gl:!!(document.getElementById("heroOrb")||{})._orbGL})'); if (s && s.ready === 'complete' && s.mood === 'string') { ok = true; break; } } catch (e) {} } await sleep(1100); if (!ok) throw new Error('page load timeout: ' + label); };
  const profile = async name => ev('(() => { const id = x => { const el = document.getElementById(x); const r = el ? el.getBoundingClientRect() : null; return el ? { css: Math.round(r.width), backing: el.width, gl: !!(el._orbGL || (el.parentElement && el.parentElement._orbGL)), x: Math.round(r.left), right: Math.round(r.right), y: Math.round(r.top), bottom: Math.round(r.bottom) } : null; }; return { vw: innerWidth, vh: innerHeight, dpr: devicePixelRatio, hero: id("heroOrb"), wave: id("waveOrb"), dock: id("dockOrb"), stage: id("orbCanvas"), scrollW: document.documentElement.scrollWidth, scrollH: document.documentElement.scrollHeight, waveParent: (() => { const r = document.querySelector(".composer").getBoundingClientRect(); return { x: Math.round(r.left), right: Math.round(r.right), y: Math.round(r.top), bottom: Math.round(r.bottom), w: Math.round(r.width) }; })(), state, orbEnergy: getComputedStyle(document.documentElement).getPropertyValue("--orb-energy").trim() }; })()');
  await send('Page.enable'); await send('Runtime.enable');
  // Legacy suites pin Auto + system light: light home, dark signature voice.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  // ---- Desktop @1x ----
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await load('desktop1x');
  let info = await profile('desktop1x'); const s1 = await shot('desktop-1x.png');
  check('desktop 1x: WebGL hero + composer orb live', !!info.hero.gl && !!info.wave.gl, JSON.stringify({ hero: info.hero.backing, wave: info.wave.backing }));
  check('desktop 1x: supersampled backing even at DPR1', info.hero.backing >= 456 && info.wave.backing >= 320, 'hero=' + info.hero.backing + ' wave=' + info.wave.backing);
  check('desktop 1x: composer orb sits inside the pill without overflow', info.wave.x > info.waveParent.x && info.wave.right < info.waveParent.right, JSON.stringify({ orb: [info.wave.x, info.wave.right], pill: [info.waveParent.x, info.waveParent.right] }));
  // ---- Desktop @2x ----
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await load('desktop2x');
  const d2 = await profile('desktop2x'); const s2 = await shot('desktop-2x.png');
  check('desktop 2x retina: backing matches the physical pixel grid', d2.dpr === 2 && d2.hero.backing >= d2.hero.css * 2 && d2.wave.backing >= 320, 'cssHero=' + d2.hero.css + ' hero=' + d2.hero.backing + ' wave=' + d2.wave.backing);
  // ---- Mobile 390 @3x ----
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 3, mobile: true });
  await load('mobile3x');
  const m = await profile('mobile3x'); const s3 = await shot('mobile-390-3x.png');
  check('mobile 390: no horizontal overflow', m.vw === 390 && m.scrollW <= 391, 'vw=' + m.vw + ' scrollW=' + m.scrollW);
  check('mobile 390: orb remains a 44-48px flat disc in the pill', m.wave.css >= 44 && m.wave.css <= 52 && m.wave.x > m.waveParent.x && m.wave.right <= m.waveParent.right, JSON.stringify({ css: m.wave.css, backing: m.wave.backing, x: m.wave.x, right: m.wave.right, pillRight: m.waveParent.right }));
  check('mobile 390: 3x retina backing stays supersampled', m.dpr === 3 && m.wave.backing >= 320 && m.hero.backing >= 500, 'hero=' + m.hero.backing + ' wave=' + m.wave.backing);
  check('mobile 390: hero + composer fit inside viewport', m.hero.x >= 0 && m.hero.right <= 390 && m.wave.right <= 390, JSON.stringify({ hero: [m.hero.x, m.hero.right], waveRight: m.wave.right }));
  // ---- Desktop @3x ----
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 3, mobile: false });
  await load('desktop3x');
  const d3 = await profile('desktop3x');
  check('desktop 3x: backing scales to the physical pixel grid', d3.dpr === 3 && d3.hero.backing >= d3.hero.css * 3 && d3.wave.backing >= 320 && d3.hero.backing <= 1400, 'cssHero=' + d3.hero.css + ' hero=' + d3.hero.backing + ' wave=' + d3.wave.backing);
  // ---- Reduced motion @1x: frozen frame ----
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await load('reduced');
  await ev('document.activeElement && document.activeElement.blur && document.activeElement.blur(); window.scrollTo(0,0);');
  await sleep(900);
  const ra = await shot('reduced-a.png'); await sleep(650); const rb = await shot('reduced-b.png');
  check('reduced motion: flat orb is perfectly still (two frames 650ms apart identical)', ra.hash === rb.hash, ra.hash + ' vs ' + rb.hash);
  const rm = await ev('({ reduced: matchMedia("(prefers-reduced-motion: reduce)").matches, energy: getComputedStyle(document.documentElement).getPropertyValue("--orb-energy").trim(), breath: getComputedStyle(document.documentElement).getPropertyValue("--orb-breath").trim() })');
  check('reduced motion: frozen flat orb clock + fixed breath', rm.reduced && rm.breath === '0.500', JSON.stringify(rm));
  console.log('screens: ' + [s1, s2, s3].map(s => s.path + ' (' + s.size + 'b)').join(', '));
  console.log('SUMMARY: ' + pass + ' passed, ' + fail + ' failed');
  ws.close(); process.exit(fail ? 1 : 0);
}
main().catch(e => { console.error('QA error:', e && e.message || e); process.exit(2); });