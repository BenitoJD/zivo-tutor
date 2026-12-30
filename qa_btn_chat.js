#!/usr/bin/env node
// Button-by-button E2E (mocked Pi): home + composer basics, theme/reasoning menus, chords,
// Style menu before first turn, live rich reply (math/quiz/blocks/sources), confidence + hint
// ladder + follow-up, voice quiz commands, reply Copy/Download/Listen/Queue/Regenerate, palette.
const fs = require('fs');
const { spawnSync } = require('child_process');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = '/Users/benito/Desktop/zivo-tutor';
const PY = ROOT + '/.venv/bin/python';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 1800))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1100) : '')); } }
function db(script) {
  const r = spawnSync(PY, ['-c', script], { cwd: ROOT, env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }), encoding: 'utf8', timeout: 40000 });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 800));
  return r.stdout.trim();
}
const seed = JSON.parse(db("exec(open('qa_seed_buttons.py').read())").split('\n').pop());

(async () => {
  const c = await connect({ out: '/tmp/zivo_btn_chat' });
  const { ev, waitFor, send, shot, errors } = c;
  await c.load('light');
  await waitFor("document.querySelectorAll('.suggestion').length === 4 && !!document.getElementById('input')", 8000);
  await sleep(300);

  // install fetch router
  await ev(`(() => {
    if (window.__btnRouter) return true;
    window.__btnRouter = true; window.__xss = undefined; window.__ZIVO_DISABLE_CLIENT_TTS__ = true;
    const orig = window.fetch; window.__origFetchBtn = orig;
    window.__chatImpl = null; window.__hintImpl = null; window.__followImpl = null; window.__quizAnsImpl = null; window.__ttsImpl = null;
    window.__chatBodies = []; window.__hintReqs = []; window.__followReqs = []; window.__quizReqs = []; window.__ttsCalls = []; window.__regenBodies = [];
    const json = (obj, status) => new Response(JSON.stringify(obj), { status: status || 200, headers: { 'Content-Type': 'application/json' } });
    window.__jsonResp = json;
    window.__wavB64 = (function () {
      const n = 8000; const buf = new ArrayBuffer(44 + n); const dv = new DataView(buf); const w = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
      w(0, 'RIFF'); dv.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt '); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, 8000, true); dv.setUint32(28, 8000, true); dv.setUint16(32, 1, true); dv.setUint16(34, 8, true); w(36, 'data'); dv.setUint32(40, n, true);
      const u8 = new Uint8Array(buf); for (let i = 44; i < u8.length; i++) u8[i] = 128; let bin = ''; for (let i = 0; i < u8.length; i++) bin += String.fromCharCode(u8[i]); return btoa(bin);
    })();
    window.fetch = function (url, opts) {
      const u = String(url); const method = ((opts && opts.method) || 'GET').toUpperCase();
      let body = null; try { body = opts && typeof opts.body === 'string' ? JSON.parse(opts.body) : null; } catch (e) {}
      if (u === '/api/chat' && method === 'POST' && window.__chatImpl) { window.__chatBodies.push(body); return Promise.resolve().then(() => window.__chatImpl(body)).then(obj => json(obj)); }
      if (u === '/api/quiz_answer' && method === 'POST' && window.__quizAnsImpl) { window.__quizReqs.push(body); return Promise.resolve().then(() => window.__quizAnsImpl(body)).then(obj => json(obj, obj && obj.__status || 200)); }
      if (u === '/api/quiz_hint' && method === 'POST' && window.__hintImpl) { window.__hintReqs.push(body); return Promise.resolve().then(() => window.__hintImpl(body)).then(obj => json(obj)); }
      if (u === '/api/quiz_followup' && method === 'POST' && window.__followImpl) { window.__followReqs.push(body); return Promise.resolve().then(() => window.__followImpl(body)).then(obj => json(obj)); }
      if (u.indexOf('/api/tts') === 0 && window.__ttsImpl) { window.__ttsCalls.push({ u, body }); return Promise.resolve().then(() => window.__ttsImpl(u, method, body)).then(obj => json(obj, obj && obj.__status || 200)); }
      return orig.apply(this, arguments);
    };
    return true;
  })()`);

  // ── 1. Home basics ─────────────────────────────────────────────────────
  const home0 = await ev("({ welcomeHidden: document.getElementById('welcome').hidden, suggestions: [...document.querySelectorAll('.suggestion')].map(b => b.textContent), voicePressed: document.getElementById('voiceToggleBtn').getAttribute('aria-pressed'), sendDisabled: document.getElementById('sendBtn').disabled, orb: !!document.getElementById('heroOrbBtn'), placeholder: document.getElementById('input').getAttribute('placeholder') })");
  await ev("(() => { const i = document.getElementById('input'); i.focus(); i.value = 'hello there'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const typedOn = await ev("({ disabled: document.getElementById('sendBtn').disabled, h: document.getElementById('input').style.height, rows: document.getElementById('input').rows })");
  await ev("(() => { const i = document.getElementById('input'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  const typedOff = await ev("document.getElementById('sendBtn').disabled");
  check('Home: welcome visible with 4 suggestion chips and orb, voice on, Send toggles disabled with empty/typed input',
    !home0.welcomeHidden && home0.suggestions.length === 4 && home0.suggestions[0] === 'Why is the sky blue?' && home0.voicePressed === 'true' && home0.sendDisabled === true && home0.orb && /Ask anything/.test(home0.placeholder || '') && typedOn.disabled === false && typedOff === true, JSON.stringify({ home0, typedOn, typedOff }));

  // ── 2. Theme menu ─────────────────────────────────────────────────────
  await ev("document.getElementById('themeBtn').click()"); await sleep(220);
  const theme0 = await ev("({ open: !document.getElementById('themeMenu').hidden, expanded: document.getElementById('themeBtn').getAttribute('aria-expanded'), opts: [...document.querySelectorAll('.theme-option')].map(o => o.dataset.themePref + ':' + o.getAttribute('aria-checked')), html: document.documentElement.dataset.theme, pref: document.documentElement.dataset.themePref })");
  await ev("document.querySelector('.theme-option[data-theme-pref=dark]').click()"); await sleep(350);
  const themeDark = await ev("({ theme: document.documentElement.dataset.theme, pref: document.documentElement.dataset.themePref, stored: localStorage.getItem('zivo-theme'), menuHidden: document.getElementById('themeMenu').hidden, label: document.getElementById('themeBtn').getAttribute('aria-label'), bg: getComputedStyle(document.body).backgroundColor })");
  await ev("document.getElementById('themeBtn').click()"); await sleep(180);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 }); await sleep(180);
  const themeEsc = await ev("({ hidden: document.getElementById('themeMenu').hidden, focus: document.activeElement && document.activeElement.id })");
  await ev("document.getElementById('themeBtn').click()"); await sleep(150);
  await ev("document.querySelector('.theme-option[data-theme-pref=auto]').click()"); await sleep(300);
  const themeAuto = await ev("({ pref: document.documentElement.dataset.themePref, theme: document.documentElement.dataset.theme, stored: localStorage.getItem('zivo-theme'), label: document.getElementById('themeBtn').getAttribute('aria-label') })");
  await ev("document.getElementById('themeBtn').click()"); await sleep(150);
  await ev("document.querySelector('.theme-option[data-theme-pref=light]').click()"); await sleep(250);
  const themeLight = await ev("({ pref: document.documentElement.dataset.themePref, theme: document.documentElement.dataset.theme, stored: localStorage.getItem('zivo-theme') })");
  check('Theme menu: opens with three options, Dark applies dark tokens + label, Escape closes and restores focus, Auto removes stored pref, Light restores',
    theme0.open && theme0.expanded === 'true' && theme0.opts.length === 3 && theme0.opts.includes('light:true') && theme0.html === 'light' && theme0.pref === 'light' &&
    themeDark.theme === 'dark' && themeDark.pref === 'dark' && themeDark.stored === 'dark' && themeDark.menuHidden && /Dark/.test(themeDark.label || '') && themeDark.bg !== 'rgb(252, 252, 250)' &&
    themeEsc.hidden && themeEsc.focus === 'themeBtn' && themeAuto.pref === 'auto' && (themeAuto.theme === 'dark' || themeAuto.theme === 'light') && themeAuto.stored === null && /Auto/.test(themeAuto.label || '') &&
    themeLight.pref === 'light' && themeLight.theme === 'light' && themeLight.stored === 'light', JSON.stringify({ theme0, themeDark, themeEsc, themeAuto, themeLight }));

  // ── 3. Reasoning menu ────────────────────────────────────────────────
  await ev("document.getElementById('reasonBtn').click()"); await sleep(200);
  const rs0 = await ev("({ open: !document.getElementById('reasonMenu').hidden, opts: [...document.querySelectorAll('#reasonMenu .reason-opt')].map(o => o.dataset.reasoning + ':' + o.getAttribute('aria-checked')), expanded: document.getElementById('reasonBtn').getAttribute('aria-expanded') })");
  await ev("document.querySelector('#reasonMenu .reason-opt[data-reasoning=high]').click()"); await sleep(220);
  const rs1 = await ev("({ menuHidden: document.getElementById('reasonMenu').hidden, pressed: [...document.querySelectorAll('#reasonMenu .reason-opt')].map(o => o.dataset.reasoning + ':' + o.getAttribute('aria-checked')), label: document.getElementById('reasonBtn').getAttribute('aria-label') || document.getElementById('reasonBtn').title, stored: (() => { try { return localStorage.getItem('zivo-reasoning'); } catch (e) { return null; } })() })");
  await ev("document.getElementById('reasonBtn').click()"); await sleep(180);
  await ev("document.querySelector('#reasonMenu .reason-opt[data-reasoning=auto]').click()"); await sleep(200);
  const rs2 = await ev("({ label: document.getElementById('reasonBtn').getAttribute('aria-label') || document.getElementById('reasonBtn').title, pressed: [...document.querySelectorAll('#reasonMenu .reason-opt')].filter(o => o.getAttribute('aria-checked') === 'true').map(o => o.dataset.reasoning) })");
  // outside click closes menu
  await ev("document.getElementById('reasonBtn').click()"); await sleep(200);
  await ev("document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))"); await sleep(180);
  const rsClosed = await ev("document.getElementById('reasonMenu').hidden");
  check('Reasoning menu: lists Auto/Low/High/Max, selecting High updates button + persists, selecting Auto restores, outside pointerdown closes',
    rs0.open && rs0.opts.join(',') === 'auto:true,low:false,high:false,max:false' && rs0.expanded === 'true' && rs1.menuHidden && rs1.pressed.includes('high:true') && /High/.test(rs1.label || '') && rs1.stored === 'high' && /Auto/.test(rs2.label || '') && rs2.pressed.join(',') === 'auto' && rsClosed, JSON.stringify({ rs0, rs1, rs2, rsClosed }));

  // ── 4. Keyboard chords: g then f, g then r, g then h ─────────────────
  async function key(k, code, vk) {
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk });
  }
  await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
  await key('g', 'KeyG', 71); await sleep(150);
  const chordPend = await ev("({ pending: ZivoShortcuts.chordPending(), hint: (document.querySelector('.chord-hint')||{}).textContent || '' })");
  await key('f', 'KeyF', 70);
  const chordF = await waitFor("document.body.dataset.page === 'sources'", 4000);
  await sleep(350);
  await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
  await key('g', 'KeyG', 71); await sleep(120); await key('r', 'KeyR', 82);
  const chordR = await waitFor("document.body.dataset.page === 'practice'", 4000);
  await sleep(350);
  await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
  await key('g', 'KeyG', 71); await sleep(120); await key('h', 'KeyH', 72);
  const chordH = await waitFor("document.body.dataset.page === 'tutor'", 4000);
  check('Keyboard chords: g shows chord hint, g+f opens Sources, g+r opens Practice hub, g+h returns to Tutor',
    chordPend.pending === true && chordF && chordR && chordH, JSON.stringify({ chordPend, chordF, chordR, chordH }));

  // ── 5. Palette basics + shortcuts key ───────────────────────────────
  await ev("document.querySelector('.side-nav-item[data-page-link=\"tutor\"]').focus()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'k', code: 'KeyK', modifiers: 4, windowsVirtualKeyCode: 75 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'k', code: 'KeyK', modifiers: 4, windowsVirtualKeyCode: 75 });
  const palOpen = await waitFor("!document.getElementById('commandPalette').hidden && document.activeElement && document.activeElement.id === 'cmdkInput'", 3000);
  await sleep(200);
  const pal0 = await ev("({ rows: document.querySelectorAll('#cmdkList .cmdk-item').length, groups: [...document.querySelectorAll('#cmdkList .cmdk-group')].map(g => g.textContent), first: document.querySelector('#cmdkList .cmdk-item').textContent.slice(0, 40), active: document.getElementById('cmdkInput').getAttribute('aria-activedescendant') })");
  await key('ArrowDown', 'ArrowDown', 40); await sleep(80); await key('ArrowDown', 'ArrowDown', 40); await sleep(80);
  const palDown = await ev("({ active: document.getElementById('cmdkInput').getAttribute('aria-activedescendant'), selected: (document.querySelector('#cmdkList .cmdk-item.is-active')||{}).id })");
  const focusBeforeEsc = await ev("document.querySelector('#cmdkList .cmdk-item.is-active').textContent.slice(0, 30)");
  await key('Escape', 'Escape', 27); await sleep(200);
  const palEsc = await ev("({ hidden: document.getElementById('commandPalette').hidden, focus: document.activeElement ? (document.activeElement.className || document.activeElement.tagName) : '' })");
  // '?' opens shortcuts (needs non-editable target)
  await ev("document.activeElement && document.activeElement.blur && document.activeElement.blur()");
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: '?', code: 'Slash', modifiers: 8, windowsVirtualKeyCode: 191 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: '?', code: 'Slash', modifiers: 8, windowsVirtualKeyCode: 191 });
  const qShortcuts = await waitFor("document.body.dataset.page === 'shortcuts'", 3000);
  const shortInfo = await waitFor("document.querySelectorAll('#pageShortcuts .sc-row, #pageShortcuts tr, #pageShortcuts .shortcut-row').length >= 10", 4000).catch(() => false);
  await ev("document.querySelector('.side-nav-item[data-page-link=\"tutor\"]').click()"); await waitFor("document.body.dataset.page === 'tutor'", 3000); await sleep(250);
  check('Palette opens on Cmd+K with all 30 commands, ArrowDown moves selection, Escape closes and restores focus; ? opens the Shortcuts page',
    palOpen && pal0.rows === 30 && pal0.groups.join(',') === 'Pages,Actions,Appearance,Help' && pal0.active === 'cmdk-opt-0' && palDown.active !== pal0.active && palDown.active === palDown.selected && palEsc.hidden && /side-nav-item/.test(palEsc.focus) && qShortcuts, JSON.stringify({ palOpen, pal0, palDown, focusBeforeEsc, palEsc, qShortcuts }));

  // ── 6. Style menu on a brand-new chat + first-turn payload ───────────
  await ev("document.getElementById('newChat').click()"); await sleep(300);
  await ev("document.getElementById('teachBtn').click()");
  const teachLoaded = await waitFor("[...document.querySelectorAll('#goalSpaceSelect option')].some(o => /Biology final/.test(o.textContent))", 5000);
  await sleep(200);
  const teach0 = await ev("({ open: !document.getElementById('teachMenu').hidden, expanded: document.getElementById('teachBtn').getAttribute('aria-expanded'), opts: [...document.querySelectorAll('#teachMenu .teach-opt')].map(o => o.dataset.persona + ':' + o.querySelector('b').textContent + ':' + o.getAttribute('aria-checked')), goals: [...document.querySelectorAll('#goalSpaceSelect option')].map(o => o.textContent), focusPersona: (document.activeElement && document.activeElement.dataset) ? document.activeElement.dataset.persona : '' })");
  await ev("document.querySelector('#teachMenu .teach-opt[data-persona=socratic]').click()"); await sleep(220);
  const teach1 = await ev("({ persona: ZivoTeach.state().persona, btnText: document.getElementById('teachBtn').textContent, cls: document.getElementById('teachBtn').className, toast: (document.querySelector('.toast')||{}).textContent || '', checked: [...document.querySelectorAll('#teachMenu .teach-opt')].filter(o => o.getAttribute('aria-checked') === 'true').map(o => o.dataset.persona) })");
  await ev("(() => { const s = document.getElementById('goalSpaceSelect'); s.value = '" + seed.goal + "'; s.dispatchEvent(new Event('change', { bubbles: true })); })()"); await sleep(250);
  const teach2 = await ev("({ goal: ZivoTeach.state().goalSpaceId, aria: document.getElementById('teachBtn').getAttribute('aria-label'), text: document.getElementById('teachBtn').textContent, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))"); await sleep(180);
  const teachOutside = await ev("({ open: ZivoTeach.state().open, expanded: document.getElementById('teachBtn').getAttribute('aria-expanded') })");
  await ev("document.getElementById('teachBtn').click()"); await sleep(220);
  await key('Escape', 'Escape', 27); await sleep(200);
  const teachEsc = await ev("({ open: ZivoTeach.state().open, focus: document.activeElement && document.activeElement.id })");
  // open again and use the Settings link
  await ev("document.getElementById('teachBtn').click()"); await sleep(220);
  await ev("document.getElementById('teachGoalsLink').click()");
  const goSettings = await waitFor("document.body.dataset.page === 'settings' && document.activeElement && document.activeElement.id === 'goalNameInput'", 5000);
  await ev("document.querySelector('.side-nav-item[data-page-link=\"tutor\"]').click()"); await waitFor("document.body.dataset.page === 'tutor'", 3000); await sleep(350);
  const teach3 = await ev("({ persona: ZivoTeach.state().persona, goal: ZivoTeach.state().goalSpaceId })");
  check('Style menu: opens with 5 personas + goal spaces and focuses selection; choosing Socratic and a goal updates the pill and toasts; outside click and Escape close it; Settings link jumps to the goal form',
    teachLoaded && teach0.open && teach0.expanded === 'true' && teach0.opts.length === 5 && teach0.opts[0] === 'default:Default Zivo:true' && teach0.opts[2] === 'exam:Exam coach:false' && teach0.goals.includes('No goal space') && teach0.goals.includes('Biology final') && teach0.focusPersona === 'default' &&
    teach1.persona === 'socratic' && /Socratic/.test(teach1.btnText || '') && /is-custom/.test(teach1.cls || '') && /Style for this chat: Socratic guide/.test(teach1.toast || '') && teach1.checked.join(',') === 'socratic' &&
    teach2.goal === seed.goal && /Socratic guide, goal Biology final/.test(teach2.aria || '') && /Style · Socratic/.test(teach2.text || '') && /Goal space: Biology final/.test(teach2.toast || '') &&
    !teachOutside.open && teachOutside.expanded === 'false' && !teachEsc.open && teachEsc.focus === 'teachBtn' && goSettings && teach3.persona === 'socratic' && teach3.goal === seed.goal, JSON.stringify({ teachLoaded, teach0, teach1, teach2, teachOutside, teachEsc, goSettings, teach3 }));

  // ── 7. Live rich reply (mocked Pi) ───────────────────────────────────
  await ev(`(() => {
    const cloze = { type: 'cloze', title: 'Blanks', items: [{ text: 'Density is {{mass|the mass}} over {{volume|the volume}}.' }], explanation: 'Mass over volume.' };
    const short = { type: 'shortanswer', title: 'Water density', prompt: 'Density of water in kg/m3?', accepted: ['1000'], numeric: { value: 1000, tolerance: 1 }, explanation: 'About 1000 kg/m3.', hint: 'One litre is one kilogram.' };
    const worked = { type: 'worked', title: 'Block density', problem: 'Find density of 2 kg in 0.004 m3.', steps: [{ title: 'Formula', detail: 'm over V', expr: 'rho = m / V' }, { title: 'Value', detail: 'divide', expr: 'rho = 500' }], answer: { value: 500, tolerance: 0.5, unit: 'kg/m3' }, hints: ['Use kg and m3.'], explanation: '500 kg/m3.' };
    window.__chatImpl = function (body) {
      if (body.regenerate_message_id !== undefined) {
        window.__regenBodies.push(body);
        return new Promise(function (res) { setTimeout(function () { res({ ok: true, session_id: body.session_id, assistant_message_id: body.regenerate_message_id, regenerated: true, regenerated_message_id: body.regenerate_message_id, reply: 'Simpler: oxygen pulls electrons, so $\\\\delta^-$ sits on oxygen.', quiz: null, blocks: [], sources: [], review_items: [] }); }, 150); });
      }
      return new Promise(function (res) {
        setTimeout(function () {
          if (window.__chatBodies.length === 1) {
            res({ ok: true, session_id: body.session_id, assistant_message_id: 501, session_title: 'Why ice floats', reply: 'Ice floats: $\\\\rho_{ice} < \\\\rho_{water}$. Density is $\\\\frac{m}{V}$.\\n\\n$$\\\\rho = \\\\frac{m}{V}$$', quiz: { question: 'Why does ice float on water? <img src=x onerror="window.__xss=9">', options: ['Ice is warmer', 'Ice is less dense than liquid water', 'Ice has trapped air', 'Ice is salty'], answer: 1, explanation: 'Ice forms an open lattice, so $\\\\rho_{ice} < \\\\rho_{water}$.' }, blocks: [cloze, short, worked], sources: [{ n: 1, title: 'Density guide', url: 'https://example.org/density', site: 'example.org' }], review_items: [] });
          } else {
            res({ ok: true, session_id: body.session_id, assistant_message_id: 502, session_title: 'Why ice floats', reply: 'Water is polar: <b>oxygen</b> pulls electrons. $H_2O$.', quiz: { question: 'Why is water polar?', options: ['It is cold', 'It is heavy', 'Oxygen pulls electrons', 'It has no charge'], answer: 2, explanation: 'Oxygen is more electronegative ($\\chi_O > \\chi_H$).' }, blocks: [], sources: [], review_items: [] });
          }
        }, window.__chatBodies.length === 1 ? 420 : 60);
      });
    };
    return true;
  })()`);
  await ev("(() => { const i = document.getElementById('input'); i.focus(); i.value = 'Explain why ice floats.'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('sendBtn').click(); })()");
  await sleep(130);
  const thinking = await ev("({ state: state, working: !!document.querySelector('#thread .msg.ai.is-working'), sendDisabled: document.getElementById('sendBtn').disabled, welcomeHidden: document.getElementById('welcome').hidden })");
  const richReady = await waitFor("document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 1 && document.querySelectorAll('#thread .msg.ai .quiz').length === 1", 8000);
  const actionsReady = await waitFor("document.querySelector('#thread .msg.ai .reply-actions') && !document.querySelector('#thread .msg.ai .reply-actions').classList.contains('reveal-gate')", 14000);
  await sleep(300);
  const live1 = await ev(`({
    state: state, userText: (document.querySelector('#thread .msg.user .bubble')||{}).textContent,
    chatBody: window.__chatBodies[0], katex: document.querySelectorAll('#thread .msg.ai .ai-text .katex').length, display: document.querySelectorAll('#thread .msg.ai .ai-text .katex-display').length,
    rawDollar: /\\$[^$]+\\$/.test((document.querySelector('#thread .msg.ai .ai-text')||{}).textContent || ''),
    quizQ: (document.querySelector('#thread .msg.ai .quiz-question')||{}).textContent, injected: document.querySelectorAll('#thread .msg.ai img').length, xss: window.__xss,
    conf: [...document.querySelectorAll('#thread .msg.ai .quiz .conf-chip')].map(c => c.dataset.confidence + ':' + c.textContent + ':' + c.disabled), confPressed: [...document.querySelectorAll('#thread .msg.ai .quiz .conf-chip')].filter(c => c.getAttribute('aria-pressed') === 'true').length,
    blocks: [...document.querySelectorAll('#thread .msg.ai .lb-practice')].map(b => b.className.replace('lb-card lb-practice ', '')),
    replyBtns: [...document.querySelectorAll('#thread .msg.ai .reply-actions .replay .reply-label')].map(b => b.textContent.trim()), actionCount: document.querySelectorAll('#thread .msg.ai .reply-actions button').length,
    sources: document.querySelectorAll('#thread .msg.ai .sources-toggle').length, aiCount: document.querySelectorAll('#thread .msg.ai').length
  })`);
  check('Sending a message shows the thinking state, submits text + Style persona/goal, then renders a rich reply: KaTeX inline+display, sources, confidence quiz, three practice blocks, six reply actions, escaped HTML',
    thinking.state === 'thinking' && thinking.working && thinking.sendDisabled === true && thinking.welcomeHidden &&
    richReady && actionsReady && live1.state === 'idle' && live1.userText === 'Explain why ice floats.' && live1.chatBody && live1.chatBody.text === 'Explain why ice floats.' && live1.chatBody.persona === 'socratic' && live1.chatBody.goal_space_id === seed.goal && live1.chatBody.speak === true &&
    live1.katex >= 3 && live1.display >= 1 && live1.quizQ.includes('<img src=x') && live1.injected === 0 && live1.xss === undefined &&
    live1.conf.length === 3 && live1.conf[0] === 'sure:Sure:false' && live1.conf[1] === 'unsure:Unsure:false' && live1.conf[2] === 'guess:Guessed:false' && live1.confPressed === 0 &&
    live1.blocks.length === 3 && /lb-cloze-card/.test(live1.blocks[0]) && /lb-shortanswer-card/.test(live1.blocks[1]) && /lb-worked-card/.test(live1.blocks[2]) &&
    live1.sources === 1 && live1.aiCount === 1 && ['Copy', 'Download', 'Listen', 'Queue', 'Regenerate', 'Branch'].every(l => live1.replyBtns.includes(l)), JSON.stringify({ thinking, richReady, actionsReady, live1 }));

  // ── 8. Live quiz: confidence, wrong answer, hint ladder, follow-up ───
  await ev("document.querySelectorAll('#thread .msg.ai .quiz .conf-chip[data-confidence=unsure]')[0].click()"); await sleep(100);
  const confA = await ev("[...document.querySelectorAll('#thread .msg.ai .quiz .conf-chip')].map(c => c.getAttribute('aria-pressed'))");
  await ev("document.querySelectorAll('#thread .msg.ai .quiz .conf-chip[data-confidence=unsure]')[0].click()"); await sleep(100);
  const confB = await ev("[...document.querySelectorAll('#thread .msg.ai .quiz .conf-chip')].map(c => c.getAttribute('aria-pressed'))");
  await ev("document.querySelectorAll('#thread .msg.ai .quiz .conf-chip[data-confidence=guess]')[0].click()"); await sleep(100);
  const confC = await ev("[...document.querySelectorAll('#thread .msg.ai .quiz .conf-chip')].map(c => c.getAttribute('aria-pressed'))");
  await ev(`(() => {
    window.__quizAnsImpl = function () { return { ok: true, result: { correct: false } }; };
    window.__hintImpl = function (b) { return { ok: true, rung: b.rung, total: 4, hint: 'Hint rung ' + b.rung + ' points at the open lattice and $x^2$ geometry.', hints_used: b.rung, cached: false }; };
    window.__followImpl = function (b) { return { ok: true, session_id: b.session_id, user_message_id: 601, assistant_message_id: 602, visible_text: 'Explain my mistake on: Why does ice float on water?', reasoning_effort: 'high', reply: 'Picture a crowded dance floor: $\\rho_{ice} < \\rho_{water}$ means the solid takes more room. <script>window.__xss=8<\/script>', quiz: { question: 'Fresh check on ice?', options: ['It is colder', 'It is less dense', 'It has air', 'It is lighter salt'], answer: 1, explanation: 'Ice is less dense because water forms an open lattice.' }, blocks: [], sources: [] }; };
    window.__ttsImpl = function (u, method, body) { return { ok: true, audio_b64: window.__wavB64, audio_sec: 0.1, text: body && body.text || '', segments: [] }; };
    document.querySelectorAll('#thread .msg.ai .quiz-option')[0].click();
    return true;
  })()`);
  const wrongOk = await waitFor("document.querySelector('#thread .msg.ai .quiz').classList.contains('answered') && !!document.querySelector('#thread .msg.ai .quiz-remedy .remedy-hint') === false", 5000);
  await sleep(220);
  const wrong = await ev(`(() => {
    const q = document.querySelector('#thread .msg.ai .quiz'); const opts = [...q.querySelectorAll('.quiz-option')]; const conf = [...q.querySelectorAll('.conf-chip')];
    return { chosen: q.dataset.chosen, answered: q.classList.contains('answered'), correctIdx: opts.findIndex(o => o.classList.contains('correct')), incorrectIdx: opts.findIndex(o => o.classList.contains('incorrect')), allDisabled: opts.every(o => o.disabled),
      feedback: q.querySelector('.quiz-feedback').textContent, fbKatex: q.querySelectorAll('.quiz-feedback .katex').length, confDisabled: conf.every(c => c.disabled), confOn: (conf.find(c => c.getAttribute('aria-pressed') === 'true')||{}).dataset ? conf.find(c => c.getAttribute('aria-pressed') === 'true').dataset.confidence : '', confLocked: conf[0].parentNode.dataset.locked,
      remedyHidden: q.querySelector('.quiz-remedy').hidden, remedyBtns: [...q.querySelectorAll('.quiz-remedy .remedy-btn')].map(b => b.textContent), req: window.__quizReqs.slice(-1)[0] };
  })()`);
  await ev("document.querySelector('#thread .msg.ai .quiz-remedy .remedy-btn').click()");
  const hint1ok = await waitFor("document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hint').length === 1", 5000);
  await sleep(220);
  const hint1 = await ev("({ hints: [...document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hint')].map(h => h.textContent), katex: document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hints .katex').length, btn: document.querySelector('#thread .msg.ai .quiz-remedy .remedy-btn').textContent, reqs: window.__hintReqs.map(r => r.rung) })");
  for (let n = 2; n <= 4; n++) {
    await ev("(() => { const b = document.querySelector('#thread .msg.ai .quiz-remedy .remedy-btn'); if (!b.disabled) b.click(); })()");
    await waitFor("document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hint').length === " + n, 5000);
    await sleep(140);
  }
  const hint4 = await ev("({ hints: [...document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hint')].map(h => h.textContent), btn: document.querySelector('#thread .msg.ai .quiz-remedy .remedy-btn').textContent, btnDisabled: document.querySelector('#thread .msg.ai .quiz-remedy .remedy-btn').disabled, reqs: window.__hintReqs.map(r => r.rung), katex: document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-hints .katex').length })");
  await ev("document.querySelectorAll('#thread .msg.ai .quiz-remedy .remedy-btn')[1].click()");
  const followOk = await waitFor("document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 2 && (() => { const rows=document.querySelectorAll('#thread .msg.ai'); const last=rows[rows.length-1]; return !!last.querySelector('.quiz') && /crowded dance floor/.test((last.querySelector('.ai-text')||{}).textContent || ''); })()", 5000);
  await sleep(220);
  const follow = await ev(`(() => {
    const rows = [...document.querySelectorAll('#thread .msg.ai')];
    const oldRow = rows[0], last = rows[rows.length - 1];
    const users = [...document.querySelectorAll('#thread .msg.user')];
    return {
      text: (last.querySelector('.ai-text')||{}).textContent,
      katex: last.querySelectorAll('.ai-text .katex').length,
      btn: oldRow.querySelectorAll('.quiz-remedy .remedy-btn')[1].textContent,
      reqs: window.__followReqs,
      scripts: last.querySelectorAll('script').length,
      xss: window.__xss,
      aiCount: rows.length,
      userText: (users[users.length - 1].querySelector('.bubble')||{}).textContent,
      oldInline: !!oldRow.querySelector('.remedy-followup'),
      oldCardBg: getComputedStyle(oldRow.querySelector('.quiz-remedy')).backgroundColor,
      oldCardBorder: getComputedStyle(oldRow.querySelector('.quiz-remedy')).borderTopWidth,
      oldTitleDisplay: getComputedStyle(oldRow.querySelector('.remedy-title')).display,
      freshQuizQ: (last.querySelector('.quiz-question')||{}).textContent
    };
  })()`);
  check('Live quiz: confidence chips toggle and lock on answer; wrong pick marks A wrong/B right, shows feedback with math, reveals a quiet remediation row; cached-style hint ladder renders 4 math hints and disables; Explain my mistake opens as a normal new turn with a safe math reply and fresh check',
    confA.join(',') === 'false,true,false' && confB.join(',') === 'false,false,false' && confC.join(',') === 'false,false,true' && wrongOk && wrong.chosen === '0' && wrong.correctIdx === 1 && wrong.incorrectIdx === 0 && wrong.allDisabled && /^Not quite\. The correct answer is B\./.test(wrong.feedback || '') && wrong.fbKatex >= 1 && wrong.confDisabled && wrong.confOn === 'guess' && wrong.confLocked === 'true' && wrong.remedyHidden === false && wrong.remedyBtns.join('|') === 'Get a hint|Explain my mistake' && wrong.req && wrong.req.answer === 0 && wrong.req.confidence === 'guess' && wrong.req.message_id === 501 &&
    hint1ok && hint1.hints.length === 1 && /Hint 1 of 4/.test(hint1.hints[0]) && hint1.katex >= 1 && hint1.btn === 'Another hint (1 of 4)' && hint1.reqs.join(',') === '1' &&
    hint4.hints.length === 4 && /Hint 4 of 4/.test(hint4.hints[3]) && hint4.btn === 'All hints shown' && hint4.btnDisabled && hint4.reqs.join(',') === '1,2,3,4' && hint4.katex >= 4 &&
    followOk && /crowded dance floor/.test(follow.text || '') && follow.katex >= 1 && follow.btn === 'Explain it another way' && follow.reqs.length === 1 && follow.reqs[0].message_id === 501 && follow.reqs[0].session_id && follow.scripts === 0 && follow.xss === undefined &&
    follow.aiCount === 2 && /^Explain my mistake on:/.test(follow.userText || '') && follow.oldInline === false && follow.oldTitleDisplay === 'none' && follow.oldCardBorder === '0px' && follow.freshQuizQ === 'Fresh check on ice?',
    JSON.stringify({ confA, confB, confC, wrongOk, wrong, hint1ok, hint1, hint4, followOk, follow: { text: (follow.text || '').slice(0, 90), katex: follow.katex, btn: follow.btn, reqs: follow.reqs, scripts: follow.scripts, aiCount: follow.aiCount, userText: follow.userText, oldInline: follow.oldInline, oldCardBorder: follow.oldCardBorder, freshQuizQ: follow.freshQuizQ } }));

  // ── 9. Second live reply + voice quiz commands + stale Regenerate ────
  await ev("(() => { const i = document.getElementById('input'); i.value = 'Why is water polar?'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('sendBtn').click(); })()");
  const secondReady = await waitFor("document.querySelectorAll('#thread .msg.ai:not(.is-working)').length === 3 && document.querySelectorAll('#thread .msg.ai')[2].querySelector('.quiz') && !document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-actions').classList.contains('reveal-gate')", 14000);
  await sleep(300);
  const afterSecond = await ev(`(() => {
    const rows = [...document.querySelectorAll('#thread .msg.ai')];
    return { n: rows.length, regen0: !!rows[0].querySelector('.reply-regen'), regen1: !!rows[1].querySelector('.reply-regen'), ids: rows.map(r => r.dataset.messageId), secondQuizText: /Water is polar/.test(rows[2].querySelector('.ai-text').textContent), katex: rows[2].querySelectorAll('.ai-text .katex').length, runtimeQ: lastQuizRuntime && lastQuizRuntime.question, runtimeAnswered: lastQuizRuntime && lastQuizRuntime.answered(), body: window.__chatBodies[1] };
  })()`);
  // voice: read quiz
  await ev("ZivoVoiceCmd.run({ matched: true, action: 'read_quiz', args: {}, say: '' })"); await sleep(400);
  const readQuiz = await ev("({ calls: window.__ttsCalls.map(c => ({ u: c.u, text: c.body && c.body.text })), runtimeAnswered: lastQuizRuntime.answered() })");
  // confidence sure then answer via voice option C (=2)
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.conf-chip[data-confidence=sure]').click()"); await sleep(120);
  await ev("(async () => { return await ZivoVoiceCmd.run({ matched: true, action: 'answer_option', args: { option: 2 }, say: '' }); })()");
  const correctOk = await waitFor("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.quiz').classList.contains('answered')", 5000);
  await sleep(260);
  const correct = await ev(`(() => {
    const row = document.querySelectorAll('#thread .msg.ai')[2]; const q = row.querySelector('.quiz'); const conf = [...q.querySelectorAll('.conf-chip')]; const opts = [...q.querySelectorAll('.quiz-option')];
    return { chosen: q.dataset.chosen, answered: q.classList.contains('answered'), feedback: q.querySelector('.quiz-feedback').textContent, fbKatex: q.querySelectorAll('.quiz-feedback .katex').length, remedyHidden: q.querySelector('.quiz-remedy').hidden, confDisabled: conf.every(c => c.disabled), confOn: conf.filter(c => c.getAttribute('aria-pressed') === 'true').map(c => c.dataset.confidence), correctIdx: opts.findIndex(o => o.classList.contains('correct')), req: window.__quizReqs.slice(-1)[0], runtimeAnswered: lastQuizRuntime.answered() };
  })()`);
  check('Second reply keeps only the newest Regenerate button; voice read_quiz speaks the live quick check via TTS; voice option C answers correctly with Sure confidence, hides remediation and shows correct math feedback',
    secondReady && afterSecond.n === 3 && afterSecond.regen0 === false && afterSecond.regen1 === true && afterSecond.ids.join(',') === '501,602,502' && afterSecond.secondQuizText && afterSecond.katex >= 1 && afterSecond.runtimeQ === 'Why is water polar?' && afterSecond.runtimeAnswered === false &&
    readQuiz.calls.some(c => /Quick check\. Why is water polar\?/.test(c.text || '')) && readQuiz.runtimeAnswered === false &&
    correctOk && correct.chosen === '2' && correct.correctIdx === 2 && /^Correct\./.test(correct.feedback || '') && correct.fbKatex >= 1 && correct.remedyHidden === true && correct.confDisabled && correct.confOn.join(',') === 'sure' && correct.req && correct.req.answer === 2 && correct.req.confidence === 'sure' && correct.req.message_id === 502 && correct.runtimeAnswered === true,
    JSON.stringify({ secondReady, afterSecond, readQuiz, correctOk, correct }));

  // ── 10. Reply Copy + Download on the second reply ─────────────────────
  await ev(`(() => {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function (t) { window.__copied = t; return Promise.resolve(); } } });
    window.__dl = []; window.__lastBlob = null;
    const realCreate = URL.createObjectURL.bind(URL);
    URL.createObjectURL = function (b) { window.__lastBlob = b; return 'blob:qa-download'; };
    window.__realAnchorClick = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () { if (this.download) { window.__dl.push({ download: this.download, href: this.href }); return; } return window.__realAnchorClick.apply(this, arguments); };
    document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-copy').click();
    return true;
  })()`);
  const copyOk = await waitFor("!!window.__copied && /Water is polar/.test(window.__copied)", 3000);
  await sleep(150);
  const copyInfo = await ev("({ copied: window.__copied, label: document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-copy .reply-label').textContent, done: document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-copy').classList.contains('is-done'), toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-download').click()"); await sleep(350);
  const dlInfo = await ev("(async () => ({ dl: window.__dl.slice(), blob: window.__lastBlob ? (await window.__lastBlob.text()) : '', toast: (document.querySelector('.toast')||{}).textContent || '' }))()");
  check('Reply Copy puts the answer (with question/check) on the clipboard and shows Copied; Download builds an escaped HTML study note and triggers a download',
    copyOk && /Water is polar/.test(copyInfo.copied || '') && copyInfo.label === 'Copied' && copyInfo.done && /Copied to clipboard/.test(copyInfo.toast || '') &&
    dlInfo.dl.length === 1 && /^zivo-.*\.html$/.test(dlInfo.dl[0].download || '') && /^<!doctype html>/i.test(dlInfo.blob || '') && /Water is polar/.test(dlInfo.blob || '') && /&lt;b&gt;oxygen&lt;\/b&gt;/.test(dlInfo.blob || '') && !/<b>oxygen<\/b>/.test(dlInfo.blob || '') && /Answer downloaded/.test(dlInfo.toast || ''),
    JSON.stringify({ copyOk, copyInfo: { label: copyInfo.label, done: copyInfo.done, toast: copyInfo.toast, copiedLen: (copyInfo.copied || '').length }, dl: dlInfo.dl, blobStart: (dlInfo.blob || '').slice(0, 120), toast: dlInfo.toast }));

  // ── 11. Regenerate presets (cancel, then Simpler replaces in place) ───
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-regen').click()"); await sleep(220);
  const regen0 = await ev("({ rows: document.querySelectorAll('#thread .regen-row').length, presets: [...document.querySelectorAll('#thread .regen-row .regen-btn')].map(b => b.textContent), focus: document.activeElement && document.activeElement.textContent })");
  await ev("document.querySelector('#thread .regen-row .regen-btn.is-cancel').click()"); await sleep(160);
  const regenCancel = await ev("document.querySelectorAll('#thread .regen-row').length === 0");
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-regen').click()"); await sleep(220);
  await ev("[...document.querySelectorAll('#thread .regen-row .regen-btn')].find(b => b.textContent === 'Simpler').click()");
  const regenDone = await waitFor("document.querySelectorAll('#thread .msg.ai').length === 3 && document.querySelectorAll('#thread .regen-row').length === 0 && /Simpler: oxygen pulls electrons/.test(document.querySelectorAll('#thread .msg.ai')[2].querySelector('.ai-text').textContent) && !document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-actions').classList.contains('reveal-gate') && document.querySelectorAll('#thread .msg.ai')[2].querySelectorAll('.ai-text .katex').length >= 1", 12000);
  await sleep(350);
  const regen1 = await ev("({ aiCount: document.querySelectorAll('#thread .msg.ai').length, regenRows: document.querySelectorAll('#thread .regen-row').length, text: document.querySelectorAll('#thread .msg.ai')[2].querySelector('.ai-text').textContent, katex: document.querySelectorAll('#thread .msg.ai')[2].querySelectorAll('.ai-text .katex').length, ids: [...document.querySelectorAll('#thread .msg.ai')].map(r => r.dataset.messageId), bodies: window.__regenBodies, regen0: !!document.querySelectorAll('#thread .msg.ai')[0].querySelector('.reply-regen'), regen1: !!document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-regen'), quizGone: !document.querySelectorAll('#thread .msg.ai')[2].querySelector('.quiz') })");
  check('Regenerate opens a preset row (Retry, Simpler, With an example, Go deeper, Cancel), focuses it, cancels cleanly, and Simpler replaces the latest reply in place keeping two replies and the message id',
    regen0.rows === 1 && regen0.presets.join(',') === 'Retry,Simpler,With an example,Go deeper,Cancel' && regen0.focus === 'Retry' && regenCancel &&
    regenDone && regen1.aiCount === 3 && regen1.regenRows === 0 && regen1.bodies.length === 1 && regen1.bodies[0].regenerate_message_id === 502 && regen1.bodies[0].preset === 'simpler' && regen1.bodies[0].session_id && regen1.ids.join(',') === '501,602,502' && regen1.katex >= 1 && regen1.regen0 === false && regen1.regen1 === true && regen1.quizGone === true,
    JSON.stringify({ regen0, regenCancel, regenDone, regen1: { aiCount: regen1.aiCount, regenRows: regen1.regenRows, text: regen1.text.slice(0, 80), katex: regen1.katex, ids: regen1.ids, bodies: regen1.bodies, regen0: regen1.regen0, regen1: regen1.regen1, quizGone: regen1.quizGone } }));

  // ── 12. Listen error path, queue, mocked playback, pause/resume/next/close ──
  await ev("window.__ttsImpl = function () { return { __status: 503, ok: false, error: 'Voice engine warming up' }; };");
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-listen').click()");
  const listenErrOk = await waitFor("ZivoListen.state().visible && !ZivoListen.state().playing && !ZivoListen.state().loading && /Voice engine warming up/.test(ZivoListen.state().error || '')", 5000);
  await sleep(200);
  const listenErr = await ev("({ state: ZivoListen.state(), barHidden: document.getElementById('listenBar').hidden, caption: document.getElementById('listenCaption').textContent, toast: (document.querySelector('.toast')||{}).textContent || '', playLabel: document.getElementById('listenPlay').textContent, bodyCls: document.body.classList.contains('has-listen-bar') })");
  await ev("document.getElementById('listenClose').click()"); await sleep(180);
  const listenErrClosed = await ev("document.getElementById('listenBar').hidden && !document.body.classList.contains('has-listen-bar') && ZivoListen.state().count === 0");
  // now mocked success with valid wav + segments
  await ev(`(() => {
    window.__ttsImpl = function (u, method, body) {
      return { ok: true, audio_b64: window.__wavB64, audio_sec: 0.5, text: (body && body.text) || 'Read aloud.', segments: [{ i: 0, text: 'First read-along sentence.', start: 0, end: 0.25 }, { i: 1, text: 'Second read-along sentence.', start: 0.25, end: 0.5 }] };
    };
    return true;
  })()`);
  await ev("document.querySelectorAll('#thread .msg.ai')[0].querySelector('.reply-queue').click()"); await sleep(220);
  const q1 = await ev("({ state: ZivoListen.state(), count: document.getElementById('listenCount').textContent, play: document.getElementById('listenPlay').textContent, title: document.getElementById('listenTitle').textContent })");
  await ev("document.querySelectorAll('#thread .msg.ai')[0].querySelector('.reply-queue').click()"); await sleep(220);
  const qDup = await ev("({ count: ZivoListen.state().count, toast: (document.querySelector('.toast')||{}).textContent || '' })");
  await ev("document.querySelectorAll('#thread .msg.ai')[2].querySelector('.reply-queue').click()"); await sleep(250);
  const q2 = await ev("({ state: ZivoListen.state(), count: document.getElementById('listenCount').textContent, play: document.getElementById('listenPlay').textContent, buttons: { prev: document.getElementById('listenPrev').disabled, next: document.getElementById('listenNext').disabled } })");
  await ev("document.getElementById('listenNext').click()");
  const playOk = await waitFor("ZivoListen.state().playing && ZivoListen.state().index === 1", 5000);
  await sleep(250);
  const playing = await ev("({ state: ZivoListen.state(), count: document.getElementById('listenCount').textContent, caption: document.getElementById('listenCaption').textContent, play: document.getElementById('listenPlay').textContent, title: document.getElementById('listenTitle').textContent, barHidden: document.getElementById('listenBar').hidden, tts: window.__ttsCalls.slice(-1)[0] })");
  await ev("document.getElementById('listenPlay').click()"); await sleep(220);
  const paused = await ev("({ s: ZivoListen.state(), label: document.getElementById('listenPlay').textContent })");
  await ev("document.getElementById('listenPlay').click()"); await sleep(250);
  const resumed = await ev("({ s: ZivoListen.state(), label: document.getElementById('listenPlay').textContent })");
  await ev("document.getElementById('listenPrev').click()"); await sleep(500);
  const prevInfo = await ev("({ index: ZivoListen.state().index, count: document.getElementById('listenCount').textContent, playing: ZivoListen.state().playing, caption: document.getElementById('listenCaption').textContent })");
  await ev("document.getElementById('listenClose').click()"); await sleep(200);
  const closed = await ev("({ hidden: document.getElementById('listenBar').hidden, s: ZivoListen.state(), cls: document.body.classList.contains('has-listen-bar') })");
  check('Listen handles TTS errors gracefully; Queue adds without playing, dedupes repeats, queues a second reply; Next plays it with caption + title + Pause label; Pause/Resume and Prev work; Close clears the bar',
    listenErrOk && listenErr.state.visible && listenErr.state.playing === false && listenErr.state.error === 'Voice engine warming up' && !listenErr.barHidden && /Could not read that aloud: Voice engine warming up/.test(listenErr.caption || '') && /Could not read that aloud/.test(listenErr.toast || '') && listenErr.playLabel === 'Play' && listenErrClosed &&
    q1.state.visible && q1.state.count === 1 && q1.state.playing === false && q1.state.index === 0 && q1.count === '1 of 1' && q1.play === 'Play' &&
    qDup.count === 1 && /Already in the Listen queue/.test(qDup.toast || '') &&
    q2.state.count === 2 && q2.count === '1 of 2' && q2.state.playing === false && q2.buttons.prev === false && q2.buttons.next === false &&
    playOk && playing.state.playing && playing.state.index === 1 && playing.count === '2 of 2' && /read-along sentence\./.test(playing.caption || '') && playing.play === 'Pause' && !playing.barHidden && playing.tts && playing.tts.u.indexOf('/api/tts?message_id=502') === 0 && /Second read-along sentence|First read-along sentence/.test(playing.title || '') === false &&
    paused.s.playing === false && paused.s.paused === true && paused.label === 'Resume' && resumed.s.playing === true && resumed.label === 'Pause' &&
    prevInfo.index === 0 && prevInfo.count === '1 of 2' && /read-along sentence\./.test(prevInfo.caption || '') && closed.hidden && closed.s.count === 0 && !closed.cls,
    JSON.stringify({ listenErrOk, listenErr: { state: listenErr.state, caption: listenErr.caption, toast: listenErr.toast, playLabel: listenErr.playLabel }, listenErrClosed, q1: { count: q1.count, play: q1.play, state: { count: q1.state.count, playing: q1.state.playing, index: q1.state.index } }, qDup, q2: { count: q2.count, play: q2.play, buttons: q2.buttons, state: { count: q2.state.count, playing: q2.state.playing } }, playOk, playing: { state: { playing: playing.state.playing, index: playing.state.index, caption: playing.state.caption }, count: playing.count, caption: playing.caption, play: playing.play, title: playing.title, tts: playing.tts && playing.tts.u }, paused: { playing: paused.s.playing, paused: paused.s.paused, label: paused.label }, resumed: { playing: resumed.s.playing, label: resumed.label }, prevInfo, closed: { hidden: closed.hidden, count: closed.s.count, cls: closed.cls } }));

  await shot('chat-light');
  const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed/i.test(e));
  const realConsole = c.consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed/i.test(e));
  check('No uncaught exceptions or console errors across the chat button pass', realErrors.length === 0 && realConsole.length === 0, JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4) }));
  console.log('\nCHAT BUTTON SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (failures.length) console.log('FAILURES:\n - ' + failures.join('\n - '));
  c.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('CHAT QA FATAL', e); process.exit(2); });
