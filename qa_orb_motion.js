#!/usr/bin/env node
/* Flat Z orb motion QA: entrance/levitation, flat disc pointer nudge,
 * press scale/color feedback, hero tap-to-speak handoff, and reduced-motion stillness.
 * Requires Zivo on :8787, Chrome CDP :9222 with fake media flags, and .venv Pillow.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_orb_motion_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const sha = buf => crypto.createHash('sha256').update(buf).digest('hex').slice(0, 16);
function pixelDiffs(pairs) {
  const py = process.env.ZIVO_PYTHON || path.join(process.cwd(), '.venv/bin/python');
  const script = [
    'import json,sys',
    'from PIL import Image, ImageChops, ImageStat',
    'pairs=json.loads(sys.argv[1]); out={}',
    'for k,a,b in pairs:',
    '    ia=Image.open(a).convert("RGB"); ib=Image.open(b).convert("RGB")',
    '    d=ImageChops.difference(ia,ib); st=ImageStat.Stat(d)',
    '    changed=sum(1 for p in d.getdata() if max(p)>3)/float(ia.width*ia.height)',
    '    out[k]={"mean":round(sum(st.mean)/3.0,2),"changed":round(100.0*changed,1)}',
    'print(json.dumps(out))',
  ].join('\n');
  const r = spawnSync(py, ['-c', script, JSON.stringify(pairs)], { encoding: 'utf8', timeout: 30000 });
  if (r.status !== 0) throw new Error('pixel diff failed: ' + (r.stderr || '').slice(0, 300));
  return JSON.parse(r.stdout.trim());
}
(async () => {
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.text || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let i = 0; i < 80; i++) { await sleep(120); try { const s = await ev("({ready:document.readyState, st:typeof state, gl:!!(document.getElementById('heroOrb')||{})._orbGL})"); if (s.ready === 'complete' && s.st === 'string') break; } catch (e) {} } await sleep(400); };
  let clip = null; const frames = {};
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true, clip }); const buf = Buffer.from(r.data, 'base64'); fs.writeFileSync(path.join(OUT, name + '.png'), buf); frames[name] = path.join(OUT, name + '.png'); return sha(buf); };
  const waitState = async (want, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if ((await ev('state')) === want) return true; } catch (e) {} await sleep(100); } return false; };
  const mouse = (type, x, y, extra = {}) => send('Input.dispatchMouseEvent', Object.assign({ type, x, y, button: 'left', clickCount: 1 }, extra));
  await send('Page.enable'); await send('Runtime.enable');
  // Legacy suites pin Auto + system light: light home, dark signature voice.
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "try{localStorage.removeItem('zivo-theme')}catch(e){}" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await load();
  const rect = await ev("(() => { const r=document.getElementById('heroOrbBtn').getBoundingClientRect(); return {x:r.left,y:r.top,w:r.width,h:r.height}; })()");
  clip = { x: Math.max(0, Math.round(rect.x - 72)), y: Math.max(0, Math.round(rect.y - 72)), width: Math.round(rect.w + 144), height: Math.round(rect.h + 144), scale: 1 };
  const cx = Math.round(rect.x + rect.w / 2), cy = Math.round(rect.y + rect.h / 2);
  check('hero orb is a real button with aria-label and live WebGL canvas', await ev("(() => { const b=document.getElementById('heroOrbBtn'), c=document.getElementById('heroOrb'); return b && b.tagName==='BUTTON' && b.getAttribute('aria-label')==='Tap the orb to speak' && !!(c&&c._orbGL); })()"), 'desktop 1440x900');

  const anim = await ev("(() => { const h=getComputedStyle(document.getElementById('heroOrb')), w=getComputedStyle(document.getElementById('waveOrb')); return {hero:h.animationName, wave:w.animationName}; })()");
  check('hero entrance + levitation and composer breath animations are active', anim.hero.includes('heroOrbEnter') && anim.hero.includes('heroOrbFloat') && anim.wave.includes('orbBreathFloat'), JSON.stringify(anim));

  const t1 = await ev("(() => { const c=document.getElementById('heroOrb'); return {m:getComputedStyle(c).transform, time:Math.round(performance.now())}; })()");
  await shot('idle-a'); await sleep(900); await shot('idle-b');
  const t2 = await ev("(() => { const c=document.getElementById('heroOrb'); return {m:getComputedStyle(c).transform, time:Math.round(performance.now())}; })()");
  const tyOf = m => { const n = (m.match(/matrix\(([^)]+)\)/) || [])[1]; return n ? parseFloat(n.split(',')[5]) : 0; };
  const txOf = m => { const n = (m.match(/matrix\(([^)]+)\)/) || [])[1]; return n ? parseFloat(n.split(',')[4]) : 0; };
  check('hero orb levitates continuously (transform changes over time)', Math.abs(tyOf(t2.m) - tyOf(t1.m)) > 0.25, 'translateY ' + tyOf(t1.m).toFixed(2) + ' -> ' + tyOf(t2.m).toFixed(2) + ', dt=' + (t2.time - t1.time) + 'ms');

  await sleep(700); await shot('idle-c');
  // Pointer top-left -> bottom-right, with spring settle time.
  await mouse('mouseMoved', Math.round(rect.x + rect.w * 0.2), Math.round(rect.y + rect.h * 0.2)); await sleep(620);
  const pTL = await ev("({x:+orbPtr.x.toFixed(3), y:+orbPtr.y.toFixed(3), tx:getComputedStyle(document.documentElement).getPropertyValue('--orb-tilt-x').trim()})");
  await shot('pointer-tl');
  await mouse('mouseMoved', Math.round(rect.x + rect.w * 0.8), Math.round(rect.y + rect.h * 0.8)); await sleep(620);
  const pBR = await ev("({x:+orbPtr.x.toFixed(3), y:+orbPtr.y.toFixed(3), tx:getComputedStyle(document.documentElement).getPropertyValue('--orb-tilt-x').trim()})");
  await shot('pointer-br');
  check('pointer nudges the flat orb disc with smooth spring lag', pTL.x < -0.2 && pTL.y < -0.2 && pBR.x > 0.2 && pBR.y > 0.2 && parseFloat(pTL.tx) < -0.15 && parseFloat(pBR.tx) > 0.15, 'top-left ' + JSON.stringify(pTL) + ' bottom-right ' + JSON.stringify(pBR));

  // Press and release on the hero orb: ripple appears, then tap starts voice listening in the current light theme.
  await mouse('mouseMoved', cx, cy); await sleep(520); await shot('press-pre');
  await mouse('mousePressed', cx, cy); await sleep(170);
  const press = await ev("({pulse:+orbPulse.toFixed(3), state, voiceMode})");
  await shot('press-ripple');
  check('pressing the orb scales and darkens the flat disc (orbPulse > 0.25)', press.pulse > 0.25 && press.state === 'idle' && press.voiceMode === false, JSON.stringify(press));
  await mouse('mouseReleased', cx, cy);
  const listened = await waitState('listening', 8000); await sleep(550);
  const listenInfo = await ev("(() => { const b=document.getElementById('waveBtn').getBoundingClientRect(), s=document.getElementById('voiceOrbSlot'); return {theme:document.documentElement.dataset.theme, pref:document.documentElement.dataset.themePref, voiceMode, open:document.body.classList.contains('voice-open'), hint:document.getElementById('hint').textContent, orbW:Math.round(b.width), slotHidden:s.hidden, heroDisplay:getComputedStyle(document.getElementById('heroOrbBtn')).display, aria:document.getElementById('waveBtn').getAttribute('aria-label')}; })()");
  check('tapping the hero orb starts voice listening without flipping the light theme', listened && listenInfo.theme === 'light' && listenInfo.pref === 'auto' && listenInfo.voiceMode && listenInfo.open && listenInfo.orbW >= 92 && !listenInfo.slotHidden && listenInfo.heroDisplay === 'none' && listenInfo.hint.includes('Listening') && listenInfo.aria === 'Finish recording', JSON.stringify(listenInfo));
  await ev("document.getElementById('voiceEndBtn').click()"); const backIdle = await waitState('idle', 5000); await sleep(600);
  const restored = await ev("({state, voiceMode, open:document.body.classList.contains('voice-open'), welcomeHidden:document.getElementById('welcome').hidden, heroDisplay:getComputedStyle(document.getElementById('heroOrbBtn')).display})");
  check('blue stop cancels the hero-started recording and restores the light hero', backIdle && restored.state === 'idle' && !restored.voiceMode && !restored.open && !restored.welcomeHidden && restored.heroDisplay !== 'none', JSON.stringify(restored));

  // Let the ripple settle and confirm it does not leave a permanent ring.
  await sleep(1500);
  const settled = await ev("({pulse:+orbPulse.toFixed(3), energy:getComputedStyle(document.documentElement).getPropertyValue('--orb-energy').trim()})");
  check('press pulse decays back to the resting flat disc', settled.pulse < 0.08, JSON.stringify(settled));

  const diffs = pixelDiffs([
    ['idle', frames['idle-a'], frames['idle-b']],
    ['pointer', frames['pointer-tl'], frames['pointer-br']],
    ['press', frames['press-pre'], frames['press-ripple']],
  ]);
  check('idle levitation visibly moves the flat orb pixels', diffs.idle.mean > 0.6 && diffs.idle.changed > 3, JSON.stringify(diffs.idle));
  check('pointer tracking visibly nudges the flat orb pixels', diffs.pointer.mean > 0.8 && diffs.pointer.changed > 4, JSON.stringify(diffs.pointer));
  check('press feedback visibly changes the flat orb pixels', diffs.press.mean > 0.8 && diffs.press.changed > 4, JSON.stringify(diffs.press));

  // Reduced motion: all orb animation freezes; pointer and ripple are inert.
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }, { name: 'prefers-color-scheme', value: 'light' }] });
  await load(); await sleep(900);
  const ra = await shot('reduced-a'); await sleep(650); const rb = await shot('reduced-b');
  await mouse('mouseMoved', 48, 420); await sleep(520); // park away from the hero: no hover styling, only pointer/ripple should be tested
  const motionState = await ev("(() => { const c=document.getElementById('heroOrb'); orbRipple(1); return {ptrX:+orbPtr.x.toFixed(3), ptrY:+orbPtr.y.toFixed(3), pulse:+orbPulse.toFixed(3), heroAnim:getComputedStyle(c).animationName, waveAnim:getComputedStyle(document.getElementById('waveOrb')).animationName, reduce:matchMedia('(prefers-reduced-motion: reduce)').matches}; })()");
  await sleep(300); // keep pointer parked away from the hero so the test isolates motion/pointer/ripple
  const rc = await shot('reduced-after-ripple');
  const rdiffs = pixelDiffs([['a-b', frames['reduced-a'], frames['reduced-b']], ['b-c', frames['reduced-b'], frames['reduced-after-ripple']]]);
  const still = rdiffs['a-b'].changed === 0 && rdiffs['b-c'].changed === 0 && rdiffs['a-b'].mean < 0.2 && rdiffs['b-c'].mean < 0.2;
  check('reduced motion freezes the flat orb and ignores pointer/press', still && motionState.reduce && Math.abs(motionState.ptrX) < 0.001 && Math.abs(motionState.ptrY) < 0.001 && motionState.pulse === 0 && motionState.heroAnim === 'none' && motionState.waveAnim === 'none', JSON.stringify({ hashes: [ra, rb, rc], rdiffs, motionState }));
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  check('no uncaught page exceptions or console errors', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nMOTION SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; frames=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('MOTION QA FATAL', e); process.exit(2); });
