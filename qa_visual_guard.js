#!/usr/bin/env node
/* Visual coherence frontend QA: a reply that once referenced a missing picture now shows a
 * same-reply sketch placeholder above the quiz, lets the learner answer while it renders,
 * swaps in the finished SVG, and degrades cleanly if illustration fails. Uses a stubbed
 * /api/diagram_job so no LLM/illustrator call is needed. Requires Zivo on :8787, Chrome CDP :9222.
 */
const fs = require('fs');
const path = require('path');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_visual_guard_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); } else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); } }
const QUIZ = { question: 'Which statement best describes the Big Bang?', options: ['An explosion of matter outward from one point into empty space', 'The expansion of space itself, so the universe was hotter and denser in the past', 'The moment the first stars and galaxies lit up', 'A theory that the universe is static and unchanging'], answer: 1, explanation: 'The Big Bang describes space itself expanding, so the universe was denser and hotter everywhere in the past. The explosion picture is the tempting misconception.' };
const REPLY = 'Happy to. Let us start with a foundational one about what the Big Bang actually is. Pick the answer that matches the explanation.';
(async () => {
  const goodSvg = fs.readFileSync(path.join(process.cwd(), 'harness/skills/diagram/scripts/fixtures/good.svg'), 'utf8');
  const tabs = await (await fetch(CDP + '/json/list')).json(); const page = tabs.find(t => t.type === 'page');
  if (!page) throw new Error('no CDP page');
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0; const pend = new Map(); const errors = [];
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const { res, rej } = pend.get(m.id); pend.delete(m.id); m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result); return; } if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || m.params.exceptionDetails.exception?.description)) || 'exception'); if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 220)); };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500)); return r.result ? r.result.value : undefined; };
  const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
  const load = async () => { await send('Page.navigate', { url: APP + '/' }); for (let k = 0; k < 80; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string') break; } catch (e) {} } await sleep(750); };
  const waitFor = async (expr, ms = 5000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(80); } return false; };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 2, mobile: false });
  await load();

  const install = async mode => ev("(() => { window.__goodSvg=" + JSON.stringify(goodSvg) + "; window.__jobMode=" + JSON.stringify(mode) + "; if(!window.__origFetch) window.__origFetch=window.fetch; window.fetch=function(url, opts){ if(String(url).indexOf('/api/diagram_job')!==-1){ if(window.__jobMode==='failed') return Promise.resolve(new Response(JSON.stringify({ok:true,status:'failed',diagram:null}),{status:200,headers:{'Content-Type':'application/json'}})); return Promise.resolve(new Response(JSON.stringify({ok:true,status:'ready',diagram:window.__goodSvg}),{status:200,headers:{'Content-Type':'application/json'}})); } return window.__origFetch.apply(this, arguments); }; })()");
  const inject = async jobId => ev("(() => { hideWelcome(); addUser('Can you test my knowledge of the Big Bang?'); const a=addAssistant(" + JSON.stringify(REPLY) + ", null, 'max', " + JSON.stringify(QUIZ) + ", null, " + JSON.stringify(jobId) + "); a.complete(); setState('idle'); jumpDown(); return true; })()");
  const snap = async () => ev("(() => { const row=document.querySelector('#thread .msg.ai:last-child'); const text=row.querySelector('.ai-text'); const slot=row.querySelector('.diagram-slot'); const pending=row.querySelector('.diagram-pending'); const card=row.querySelector('.diagram-card'); const quiz=row.querySelector('.quiz'); const opts=row.querySelectorAll('.quiz-option'); const order=slot&&quiz?slot.compareDocumentPosition(quiz):null; return {reply:text?text.textContent:null, rawMarkers:row.textContent.includes('[[DIAGRAM]]')||row.textContent.includes('[[QUIZ]]')||/picture we just built|matches the picture/i.test(row.textContent), pending:!!pending, pendingText:pending?pending.textContent.replace(/\\s+/g,' ').trim().slice(0,120):null, pendingRole:pending?pending.getAttribute('role'):null, pendingAria:pending?pending.getAttribute('aria-label'):null, svgRole:card&&card.querySelector('svg')?card.querySelector('svg').getAttribute('role'):null, svgCount:row.querySelectorAll('.diagram-card svg').length, cardCount:row.querySelectorAll('.diagram-card').length, slotExists:!!slot, slotRole:slot?slot.getAttribute('role'):null, quizCount:row.querySelectorAll('.quiz').length, quizDisabled:[...opts].some(o=>o.disabled), optCount:opts.length, feedback:quiz&&quiz.querySelector('.quiz-feedback')?quiz.querySelector('.quiz-feedback').textContent.trim():'', slotBeforeQuiz: order!==null ? !!(order & Node.DOCUMENT_POSITION_FOLLOWING) : false, svgViewBox:card&&card.querySelector('svg')?card.querySelector('svg').getAttribute('viewBox'):null}; })()");

  // Scenario A: recovery job resolves to a finished illustration.
  await install('ready'); await inject('visual-recovery-ready'); await sleep(120);
  const pending = await snap(); await shot('recovery-pending');
  check('self-contained reply never claims a missing picture', !!pending.reply && /matches the explanation/.test(pending.reply) && !/picture|diagram/i.test(pending.reply), JSON.stringify({ reply: pending.reply }));
  check('illustration placeholder appears above the quiz while the job is pending', pending.pending && /Illustrator is sketching this diagram/.test(pending.pendingText || '') && pending.pendingRole === 'img' && /sketching/i.test(pending.pendingAria || '') && pending.svgCount === 0 && pending.quizCount === 1 && pending.slotBeforeQuiz && pending.optCount === 4 && !pending.rawMarkers, JSON.stringify(pending));
  // The quiz is usable immediately, before the illustration resolves.
  await ev("document.querySelector('#thread .msg.ai:last-child .quiz-option:nth-child(2)').click()"); await sleep(160);
  const answered = await snap();
  check('quiz stays usable while the illustration is still pending', /Correct\./.test(answered.feedback) && answered.feedback.length > 20, JSON.stringify({ feedback: answered.feedback.slice(0, 110) }));
  const gotSvg = await waitFor("!!document.querySelector('#thread .msg.ai:last-child .diagram-card svg')", 5000); await sleep(160);
  const final = await snap(); await shot('recovery-final');
  check('resolved job swaps the placeholder for one valid SVG in the same slot above the quiz', gotSvg && final.svgCount === 1 && final.cardCount === 1 && !final.pending && final.quizCount === 1 && final.slotBeforeQuiz && final.svgRole === 'group' && final.svgViewBox === '0 0 480 300' && !final.rawMarkers && final.optCount === 4 && /Correct\./.test(final.feedback), JSON.stringify(final));

  // Scenario B: illustrator failure removes the placeholder cleanly; text and quiz survive.
  await load(); await install('failed'); await inject('visual-recovery-failed'); await sleep(120);
  const pendingFail = await snap();
  const cleaned = await waitFor("!document.querySelector('#thread .msg.ai:last-child .diagram-pending') && !document.querySelector('#thread .msg.ai:last-child .diagram-slot')", 5000); await sleep(160);
  const failed = await snap();
  check('failed recovery removes the placeholder without leaving a blank card or losing the quiz', pendingFail.pending && cleaned && !failed.pending && !failed.slotExists && failed.svgCount === 0 && failed.cardCount === 0 && failed.quizCount === 1 && failed.optCount === 4 && /matches the explanation/.test(failed.reply || '') && !failed.rawMarkers, JSON.stringify({ pending: pendingFail.pending, failed }));
  check('no uncaught page exceptions or console errors across recovery QA', errors.length === 0, errors.slice(0, 4).join(' | '));
  console.log('\nVISUAL GUARD SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
  if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('VISUAL GUARD QA FATAL', e); process.exit(2); });
