#!/usr/bin/env node
/* Learner profile + system memory QA:
 * sidebar About you prompt, onboarding profile modal (ARIA dialog, focus, Escape,
 * backdrop, skip, error retention), Settings "About you & memory" card with live
 * editing and memory add/remove, Pi memory updates applying through /api/chat,
 * XSS-safe rendering, Light/Dark/mobile/fold fit, flat audit and zero console errors.
 * Uses real Postgres (zivo_tutor_test via ZIVO_DATABASE_URL) for profile + memories. */
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8787';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_profile_qa';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); } }
const PY = path.join(process.cwd(), '.venv/bin/python');
function py(code) {
  const res = spawnSync(PY, ['-c', code], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }) });
  if (res.status !== 0) throw new Error('python failed: ' + ((res.stderr || '') + (res.stdout || '')).slice(-500));
  return (res.stdout || '').trim();
}
const CLEAN_PY = `import history_db
history_db.init_db()
with history_db._connect() as conn:
    conn.execute('TRUNCATE TABLE learner_profile, learner_memories RESTART IDENTITY')
    conn.execute('TRUNCATE TABLE chat_sessions RESTART IDENTITY CASCADE')
    conn.execute('TRUNCATE TABLE writing_reviews RESTART IDENTITY')
print('cleaned')`;
const SNAP_PY = `import json, history_db
p = history_db.get_learner_profile()
ms = history_db.list_learner_memories()
print(json.dumps({'profile': p, 'memories': ms}))`;
const FLAT_AUDIT = `(() => {
  const bad = [];
  const orbClasses = ['orb-canvas', 'hero-orb-wrap', 'wave', 'voice-dock-orb'];
  const isOrbEl = el => !!(el.classList && orbClasses.some(c => el.classList.contains(c)));
  const checkEl = (el, pseudo) => {
    if (pseudo) { if (el.closest && el.closest('.hero-orb-wrap, .wave, .voice-dock-orb')) return; }
    else if (isOrbEl(el)) return;
    const cs = getComputedStyle(el, pseudo || null);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    if (pseudo && cs.content === 'none') return;
    const rec = {};
    if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.bg = cs.backgroundImage.slice(0, 80);
    if (cs.boxShadow && cs.boxShadow !== 'none') rec.shadow = cs.boxShadow.slice(0, 80);
    if (cs.textShadow && cs.textShadow !== 'none') rec.ts = cs.textShadow.slice(0, 60);
    if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 60);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdrop = cs.backdropFilter.slice(0, 60);
    if (Object.keys(rec).length) bad.push({ where: (el.tagName + '.' + (typeof el.className === 'string' ? el.className : '')).slice(0, 70) + (pseudo || ''), rec });
  };
  document.querySelectorAll('body *').forEach(el => { checkEl(el); checkEl(el, '::before'); checkEl(el, '::after'); });
  return bad.slice(0, 6);
})()`;

(async () => {
  let ws = null; let closeTarget = async () => {};
  try {
    py(CLEAN_PY);
    const page = await (await fetch(CDP + '/json/new?' + encodeURIComponent(APP + '/?qa=profile0'), { method: 'PUT' })).json();
    if (!page || !page.webSocketDebuggerUrl) throw new Error('no CDP page');
    const targetId = page.id;
    ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description || m.params.exceptionDetails.text)) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 240));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    closeTarget = async () => { try { await fetch(CDP + '/json/close/' + targetId); } catch (e) {} };
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const waitFor = async (expr, ms = 5000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(70); } return false; };
    const shot = async name => { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); };
    const viewport = async (w, h, dpr = 1, mobile = false) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile });
    const waitReady = async () => { for (let k = 0; k < 90; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string' && (await ev('typeof ZivoProfile')) === 'object') break; } catch (e) {} } await sleep(600); };
    let loadSeq = 0;
    const load = async (theme, w = 1440, h = 900, dpr = 1, mobile = false) => {
      await viewport(w, h, dpr, mobile);
      try { if ((await ev('location.origin')) !== APP) { await send('Page.navigate', { url: APP + '/' }); await waitReady(); } } catch (e) {}
      if (theme) await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-voice','on');localStorage.setItem('zivo-reasoning','auto');localStorage.removeItem('zivo-voice-speed');localStorage.removeItem('zivo-sidebar-collapsed');}catch(e){}");
      await send('Page.navigate', { url: APP + '/?qa=profile' + (++loadSeq) }); await waitReady(); await send('Page.bringToFront'); await sleep(200);
      await waitFor("ZivoProfile.state().loaded === true", 4000); await sleep(150);
    };
    const profileDb = () => JSON.parse(py(SNAP_PY));
    const baseProfile = { name: 'Asha', location: 'Pune, India', profession: 'Physics teacher', about: 'Preparing a class 12 electromagnetism unit.' };

    await send('Page.enable'); await send('Runtime.enable'); await send('DOM.enable'); await send('Page.bringToFront');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await load('light');

    // 1. Fresh profile prompt in the sidebar
    const p0 = await ev(`(() => {
      const host = document.getElementById('profilePrompt'), btn = document.getElementById('profilePromptBtn');
      if (!host || !btn) return { missing: true };
      const hr = host.getBoundingClientRect(), sr = document.getElementById('historySidebar').getBoundingClientRect(), br = btn.getBoundingClientRect();
      const cs = getComputedStyle(btn), search = document.getElementById('historySearch').getBoundingClientRect(), scroll = document.getElementById('historyScroll').getBoundingClientRect();
      return { hidden: host.hidden, title: btn.querySelector('.profile-prompt-title').textContent, sub: btn.querySelector('.profile-prompt-sub').textContent,
        ariaHas: btn.getAttribute('aria-haspopup'), ariaControls: btn.getAttribute('aria-controls'), icon: !!btn.querySelector('.profile-prompt-ico svg'),
        hostInside: hr.left >= sr.left && hr.right <= sr.right && hr.bottom <= 900 && hr.top >= scroll.bottom - 1,
        belowSearch: hr.top >= search.bottom - 1, btnInside: br.left >= sr.left && br.right <= sr.right && br.bottom <= 900,
        bg: cs.backgroundColor, img: cs.backgroundImage, shadow: cs.boxShadow, modalHidden: document.getElementById('profileModal').hidden,
        loaded: ZivoProfile.state().loaded, stateName: ZivoProfile.state().profile.name, stateOnboarded: ZivoProfile.state().profile.onboarded, sw: document.documentElement.scrollWidth, vw: innerWidth };
    })()`);
    check('Fresh profile shows a flat sidebar invite ("Tell Zivo about you") with profile icon, dialog ARIA, below search and inside the sidebar; no modal auto-opens',
      !p0.missing && p0.hidden === false && p0.title === 'Tell Zivo about you' && p0.sub === 'Name, city, work, goals' && p0.ariaHas === 'dialog' && p0.ariaControls === 'profileModal' && p0.icon &&
      p0.hostInside && p0.belowSearch && p0.btnInside && p0.bg === 'rgb(255, 255, 255)' && p0.img === 'none' && p0.shadow === 'none' && p0.modalHidden === true && p0.loaded && p0.stateName === '' && p0.stateOnboarded === false && p0.sw <= p0.vw,
      JSON.stringify(p0));
    await shot('home-prompt-light');

    // 2. Open modal: ARIA, focus, flat, viewport fit
    await ev("document.getElementById('profilePromptBtn').focus(); document.getElementById('profilePromptBtn').click();"); await sleep(320);
    const m0 = await ev(`(() => {
      const ov = document.getElementById('profileModal'), panel = ov.querySelector('.profile-panel'), r = panel.getBoundingClientRect(), cs = getComputedStyle(panel);
      const ovcs = getComputedStyle(ov);
      return { open: !ov.hidden, role: panel.getAttribute('role'), modal: panel.getAttribute('aria-modal'), labelledby: panel.getAttribute('aria-labelledby'),
        title: document.getElementById('profileModalTitle').textContent, focus: document.activeElement && document.activeElement.id,
        bodyOpen: document.body.classList.contains('profile-open'), bodyOverflow: getComputedStyle(document.body).overflow,
        rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)], vw: innerWidth, vh: innerHeight,
        panelBg: cs.backgroundColor, panelImg: cs.backgroundImage, panelShadow: cs.boxShadow, panelFilter: cs.filter, overlayImg: ovcs.backgroundImage, overlayBackdrop: ovcs.backdropFilter,
        skip: document.getElementById('profileSkipBtn').textContent, save: document.getElementById('profileSaveBtn').textContent,
        fields: ['profileNameInput', 'profileLocationInput', 'profileProfessionInput', 'profileAboutInput'].map(id => ({ id, max: document.getElementById(id).maxLength, value: document.getElementById(id).value })),
        sw: document.documentElement.scrollWidth };
    })()`);
    check('Profile modal opens as a focused ARIA dialog (aria-modal, labelled title, name input focused, body scroll locked) with a flat solid panel inside the 1440x900 viewport and four empty fields',
      m0.open && m0.role === 'dialog' && m0.modal === 'true' && m0.labelledby === 'profileModalTitle' && m0.title === 'About you' && m0.focus === 'profileNameInput' &&
      m0.bodyOpen && m0.bodyOverflow === 'hidden' && m0.rect[0] >= 0 && m0.rect[1] >= 0 && m0.rect[2] <= m0.vw && m0.rect[3] <= m0.vh &&
      m0.panelBg === 'rgb(255, 255, 255)' && m0.panelImg === 'none' && m0.panelShadow === 'none' && m0.panelFilter === 'none' && m0.overlayImg === 'none' && m0.overlayBackdrop === 'none' &&
      m0.skip === 'Skip for now' && m0.save === 'Save & remember' && m0.fields.map(f => f.max).join(',') === '80,120,120,800' && m0.fields.every(f => f.value === '') && m0.sw <= m0.vw,
      JSON.stringify(m0));
    await shot('modal-light');

    // 3. Save failure keeps modal open with values and an error status
    await ev(`(() => {
      window.__realFetch = window.fetch;
      window.fetch = function(url, opts) {
        if (String(url).indexOf('/api/profile') !== -1 && opts && String(opts.method || '').toUpperCase() === 'POST') {
          return Promise.resolve(new Response(JSON.stringify({ ok: false, error: 'History database unavailable: test outage' }), { status: 503, headers: { 'Content-Type': 'application/json' } }));
        }
        return window.__realFetch.apply(this, arguments);
      };
      const set = (id, v) => { const el = document.getElementById(id); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); };
      set('profileNameInput', 'Asha'); set('profileLocationInput', 'Pune, India');
      document.getElementById('profileSaveBtn').click(); return true;
    })()`);
    await waitFor("document.getElementById('profileModalStatus').classList.contains('is-error')", 3000); await sleep(120);
    const mErr = await ev("({ open: !document.getElementById('profileModal').hidden, status: document.getElementById('profileModalStatus').textContent, errClass: document.getElementById('profileModalStatus').classList.contains('is-error'), name: document.getElementById('profileNameInput').value, disabled: document.getElementById('profileSaveBtn').disabled, saveText: document.getElementById('profileSaveBtn').textContent, db: null })");
    check('If saving fails (503), the modal stays open, keeps the typed values, re-enables controls and shows the error status',
      mErr.open && /History database unavailable/.test(mErr.status) && mErr.errClass && mErr.name === 'Asha' && mErr.disabled === false && mErr.saveText === 'Save & remember', JSON.stringify(mErr));

    // 4. Real save persists profile + updates sidebar prompt, focus and toast
    await ev("window.fetch = window.__realFetch; (()=>{ const set=(id,v)=>{const el=document.getElementById(id); el.value=v; el.dispatchEvent(new Event('input',{bubbles:true}));}; set('profileLocationInput','Pune, India'); set('profileProfessionInput','Physics teacher'); set('profileAboutInput','Preparing a class 12 electromagnetism unit.'); return true; })()");
    await ev("document.getElementById('profileSaveBtn').click()");
    await waitFor("document.getElementById('profileModal').hidden && ZivoProfile.state().profile.name === 'Asha'", 5000); await sleep(300);
    const saved = await ev("({ hidden: document.getElementById('profileModal').hidden, bodyOpen: document.body.classList.contains('profile-open'), focus: document.activeElement && document.activeElement.id, promptTitle: (document.querySelector('#profilePrompt .profile-prompt-title') || {}).textContent, promptSub: (document.querySelector('#profilePrompt .profile-prompt-sub') || {}).textContent, toast: document.getElementById('toast').textContent, toastOn: document.getElementById('toast').classList.contains('show'), state: ZivoProfile.state().profile, status: document.getElementById('profileModalStatus').textContent })");
    const db1 = profileDb();
    check('Saving the modal profile writes Postgres, closes the modal, restores focus to the sidebar prompt, updates it to "Hi, Asha" and toasts confirmation',
      saved.hidden && !saved.bodyOpen && saved.focus === 'profilePromptBtn' && saved.promptTitle === 'Hi, Asha' && saved.promptSub === 'Profile & memory' && /Zivo will remember you, Asha/.test(saved.toast) && saved.toastOn &&
      saved.state.name === 'Asha' && saved.state.location === 'Pune, India' && saved.state.profession === 'Physics teacher' && saved.state.about === 'Preparing a class 12 electromagnetism unit.' && saved.state.onboarded === true &&
      db1.profile.name === 'Asha' && db1.profile.location === 'Pune, India' && db1.profile.profession === 'Physics teacher' && db1.profile.about === 'Preparing a class 12 electromagnetism unit.' && db1.profile.onboarded === true,
      JSON.stringify({ saved, db1 }));
    await shot('home-saved-light');

    // 5. Reopen prefill, Tab focus trap, Escape closes and restores focus
    await ev("document.getElementById('profilePromptBtn').click()"); await sleep(260);
    const prefill = await ev("({ name: document.getElementById('profileNameInput').value, loc: document.getElementById('profileLocationInput').value, prof: document.getElementById('profileProfessionInput').value, about: document.getElementById('profileAboutInput').value, skip: document.getElementById('profileSkipBtn').textContent, focus: document.activeElement.id })");
    await ev("document.getElementById('profileSaveBtn').focus(); document.getElementById('profileSaveBtn').dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true,cancelable:true})); true"); await sleep(80);
    const tabWrap1 = await ev("document.activeElement && document.activeElement.id");
    await ev("document.getElementById('profileClose').focus(); document.getElementById('profileClose').dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',shiftKey:true,bubbles:true,cancelable:true})); true"); await sleep(80);
    const tabWrap2 = await ev("document.activeElement && document.activeElement.id");
    await ev("document.getElementById('profileNameInput').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true})); true"); await sleep(240);
    const escClose = await ev("({ hidden: document.getElementById('profileModal').hidden, focus: document.activeElement && document.activeElement.id, bodyOpen: document.body.classList.contains('profile-open') })");
    check('Reopening prefills the profile fields and shows Cancel; Tab and Shift+Tab wrap inside the modal; Escape closes it and returns focus to the prompt',
      prefill.name === 'Asha' && prefill.loc === 'Pune, India' && prefill.prof === 'Physics teacher' && prefill.about === 'Preparing a class 12 electromagnetism unit.' && prefill.skip === 'Cancel' && prefill.focus === 'profileNameInput' &&
      tabWrap1 === 'profileClose' && tabWrap2 === 'profileSaveBtn' && escClose.hidden && escClose.focus === 'profilePromptBtn' && !escClose.bodyOpen,
      JSON.stringify({ prefill, tabWrap1, tabWrap2, escClose }));

    // 6. Backdrop click closes without saving
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(220);
    await ev("document.getElementById('profileModal').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))"); await sleep(220);
    const backdrop = await ev("({ hidden: document.getElementById('profileModal').hidden, focus: document.activeElement && document.activeElement.id, state: ZivoProfile.state().profile.name })");
    check('Clicking the dim backdrop closes the profile modal without changing the saved profile and restores focus',
      backdrop.hidden && backdrop.focus === 'profilePromptBtn' && backdrop.state === 'Asha', JSON.stringify(backdrop));

    // 7. Settings card: 6 cards, full-width flat About you & memory card, fields prefilled
    await ev("ZivoPages.go('settings');"); await sleep(650);
    const set0 = await ev(`(() => {
      const host = document.getElementById('pageSettings'), card = document.getElementById('profileCard');
      const grid = host.querySelector('.set-grid'), gr = grid.getBoundingClientRect(), cr = card.getBoundingClientRect();
      const cs = getComputedStyle(card);
      return { cards: host.querySelectorAll('.pg-card').length, card: !!card, title: (card.querySelector('.pg-card-title') || {}).textContent,
        spansGrid: Math.abs(cr.left - gr.left) <= 2 && Math.abs(cr.right - gr.right) <= 2,
        name: document.getElementById('setProfileName').value, loc: document.getElementById('setProfileLocation').value, prof: document.getElementById('setProfileProfession').value, about: document.getElementById('setProfileAbout').value,
        memoryCount: document.getElementById('setMemoryCount').textContent, emptyHidden: document.getElementById('setMemoryEmpty').hidden, emptyText: document.getElementById('setMemoryEmpty').textContent,
        items: document.querySelectorAll('#setMemoryList .mem-item').length, cardBg: cs.backgroundColor, cardImg: cs.backgroundImage, cardShadow: cs.boxShadow,
        sw: document.documentElement.scrollWidth, vw: innerWidth, page: document.body.dataset.page };
    })()`);
    check('Settings adds a full-width flat "About you & memory" card (one of 11 cards, last) prefilled from Postgres with the empty-memory message and 0 memories',
      set0.page === 'settings' && set0.cards === 11 && set0.card && set0.title === 'About you & memory' && set0.spansGrid && set0.name === 'Asha' && set0.loc === 'Pune, India' && set0.prof === 'Physics teacher' && set0.about === 'Preparing a class 12 electromagnetism unit.' &&
      set0.memoryCount === '0 memories' && set0.emptyHidden === false && /No memories yet/.test(set0.emptyText) && set0.items === 0 && set0.cardBg === 'rgb(255, 255, 255)' && set0.cardImg === 'none' && set0.cardShadow === 'none' && set0.sw <= set0.vw,
      JSON.stringify(set0));
    await ev("document.getElementById('profileCard').scrollIntoView({ block: 'start' });"); await sleep(250); await shot('settings-profile-light');

    // 8. Edit profile from Settings and save
    await ev("(() => { const set=(id,v)=>{const el=document.getElementById(id); el.value=v; el.dispatchEvent(new Event('input',{bubbles:true}));}; set('setProfileLocation','Mumbai, India'); set('setProfileProfession','Physics lecturer'); return true; })()");
    await ev("document.getElementById('setProfileSave').click()");
    await waitFor("document.getElementById('setProfileStatus').textContent === 'Profile saved.'", 4000); await sleep(200);
    const setSaved = await ev("({ status: document.getElementById('setProfileStatus').textContent, err: document.getElementById('setProfileStatus').classList.contains('is-error'), loc: ZivoProfile.state().profile.location, prof: ZivoProfile.state().profile.profession, toast: document.getElementById('toast').textContent, dirtyBtn: document.getElementById('setProfileSave').disabled })");
    const db2 = profileDb();
    check('Saving from Settings persists the edited location and profession to Postgres, syncs state, status, toast and button',
      setSaved.status === 'Profile saved.' && !setSaved.err && setSaved.loc === 'Mumbai, India' && setSaved.prof === 'Physics lecturer' && /Profile saved/.test(setSaved.toast) && !setSaved.dirtyBtn &&
      db2.profile.location === 'Mumbai, India' && db2.profile.profession === 'Physics lecturer' && db2.profile.name === 'Asha', JSON.stringify({ setSaved, db2 }));

    // 9. Add memory (Enter key), duplicate handling, XSS-safe text
    await ev("(() => { const i=document.getElementById('setMemoryInput'); i.value='Prefers short answers with one concrete example.'; i.focus(); i.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true})); return true; })()");
    await waitFor("document.querySelectorAll('#setMemoryList .mem-item').length === 1", 4000); await sleep(250);
    const mem1 = await ev(`(() => { const li = document.querySelector('#setMemoryList .mem-item'); return { items: document.querySelectorAll('#setMemoryList .mem-item').length,
      kind: (li.querySelector('.mem-kind') || {}).textContent, text: (li.querySelector('.mem-text') || {}).textContent, delLabel: (li.querySelector('.mem-del') || {}).getAttribute ? li.querySelector('.mem-del').getAttribute('aria-label') : '',
      count: document.getElementById('setMemoryCount').textContent, emptyHidden: document.getElementById('setMemoryEmpty').hidden, input: document.getElementById('setMemoryInput').value,
      promptSub: (document.querySelector('#profilePrompt .profile-prompt-sub') || {}).textContent, status: document.getElementById('setProfileStatus').textContent, toast: document.getElementById('toast').textContent }; })()`);
    const dbMem1 = profileDb();
    await ev("(() => { const i=document.getElementById('setMemoryInput'); i.value='  prefers SHORT answers with one concrete example.  '; document.getElementById('setMemoryAdd').click(); return true; })()");
    await waitFor("document.getElementById('setProfileStatus').textContent === 'Already remembered.'", 4000); await sleep(150);
    const memDup = await ev("({ count: document.getElementById('setMemoryCount').textContent, items: document.querySelectorAll('#setMemoryList .mem-item').length })");
    const xssText = '<img src=x onerror="window.__memXss=1"><script>window.__memXss=2</script>';
    await ev("(() => { window.__memXss = 0; const i=document.getElementById('setMemoryInput'); i.value=" + JSON.stringify(xssText) + "; document.getElementById('setMemoryAdd').click(); return true; })()");
    await waitFor("document.querySelectorAll('#setMemoryList .mem-item').length === 2", 4000); await sleep(200);
    const memXss = await ev("({ imgs: document.querySelectorAll('#setMemoryList img, #setMemoryList script').length, flag: window.__memXss, text: [...document.querySelectorAll('#setMemoryList .mem-text')].map(x => x.textContent), label: [...document.querySelectorAll('#setMemoryList .mem-del')].map(x => x.getAttribute('aria-label')) })");
    check('Adding a memory by Enter saves it to Postgres and renders a flat Fact pill, text, Remove button, live count and sidebar memory count; duplicates are ignored; HTML is rendered as literal text',
      mem1.items === 1 && mem1.kind === 'Fact' && mem1.text === 'Prefers short answers with one concrete example.' && /^Remove memory: Prefers short answers/.test(mem1.delLabel) && mem1.count === '1 memory' && mem1.emptyHidden && mem1.input === '' && mem1.promptSub === '1 saved memory' && mem1.status === 'Memory saved.' &&
      dbMem1.memories.length === 1 && dbMem1.memories[0].kind === 'fact' && dbMem1.memories[0].source === 'manual' &&
      memDup.count === '1 memory' && memDup.items === 1 &&
      memXss.imgs === 0 && memXss.flag === 0 && memXss.text.includes(xssText) && memXss.label.some(l => l.indexOf('<img src=x') !== -1),
      JSON.stringify({ mem1, memDup, memXss: { imgs: memXss.imgs, flag: memXss.flag, text0: memXss.text[0] } }));
    await shot('settings-memories-light');

    // 10. Delete memories
    await ev("[...document.querySelectorAll('#setMemoryList .mem-del')][0].click()"); await waitFor("document.querySelectorAll('#setMemoryList .mem-item').length === 1", 4000); await sleep(250);
    const del1 = await ev("({ count: document.getElementById('setMemoryCount').textContent, text: (document.querySelector('#setMemoryList .mem-text') || {}).textContent, promptSub: (document.querySelector('#profilePrompt .profile-prompt-sub') || {}).textContent, status: document.getElementById('setProfileStatus').textContent })");
    await ev("document.querySelector('#setMemoryList .mem-del').click()"); await waitFor("document.querySelectorAll('#setMemoryList .mem-item').length === 0", 4000); await sleep(220);
    const del2 = await ev("({ count: document.getElementById('setMemoryCount').textContent, emptyHidden: document.getElementById('setMemoryEmpty').hidden, promptSub: (document.querySelector('#profilePrompt .profile-prompt-sub') || {}).textContent, status: document.getElementById('setProfileStatus').textContent, toast: document.getElementById('toast').textContent })");
    const dbDel = profileDb();
    check('Removing memories updates the list, count, sidebar prompt, status and toast immediately; both rows disappear from Postgres',
      /1 memory/.test(del1.count) && /Prefers short answers/.test(del1.text) && del1.promptSub === '1 saved memory' && del1.status === 'Memory removed.' &&
      del2.count === '0 memories' && !del2.emptyHidden && del2.promptSub === 'Profile & memory' && del2.status === 'Memory removed.' && /Memory removed/.test(del2.toast) && dbDel.memories.length === 0,
      JSON.stringify({ del1: { count: del1.count, promptSub: del1.promptSub, status: del1.status }, del2, dbDel }));

    // 11. Chat turn with Pi memory updates (mocked /api/chat) surfaces toast and syncs UI
    const memPayload = { ok: true, reply: 'Welcome back, Asha. Here is a short answer for you.', audio_b64: null, voice_speed: 1,
      assistant_message_id: null, user_message_id: null, session_title: 'Profile memory check',
      memory: { profile_updated: ['about'], memories_added: [{ id: 99, text: 'Wants examples from everyday physics.', kind: 'goal', source: 'chat' }],
        profile: { name: 'Asha', location: 'Mumbai, India', profession: 'Physics lecturer', about: 'Loves everyday physics examples.', onboarded: true, updated_at: '2026-12-18T00:00:00+00:00' },
        memories: [{ id: 99, text: 'Wants examples from everyday physics.', kind: 'goal', source: 'chat', created_at: '2026-12-18T00:00:00+00:00' }] } };
    await ev("ZivoPages.go('tutor');"); await sleep(500);
    await ev(`(() => {
      window.__realFetch2 = window.fetch;
      window.fetch = function(url, opts) {
        if (String(url).indexOf('/api/chat') !== -1) {
          return Promise.resolve(new Response(JSON.stringify(${JSON.stringify(memPayload)}), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        return window.__realFetch2.apply(this, arguments);
      };
      const i = document.getElementById('input'); i.value = 'Explain density with an everyday example.'; i.dispatchEvent(new Event('input', { bubbles: true })); i.focus(); return true;
    })()`);
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    await waitFor("document.querySelectorAll('.msg.ai .ai-text').length >= 1 && document.getElementById('toast').classList.contains('show')", 6000); await sleep(300);
    const chatMem = await ev("({ toast: document.getElementById('toast').textContent, toastOn: document.getElementById('toast').classList.contains('show'), promptSub: (document.querySelector('#profilePrompt .profile-prompt-sub') || {}).textContent, about: ZivoProfile.state().profile.about, memories: ZivoProfile.state().memories.length, state: state })");
    await ev("window.fetch = window.__realFetch2; ZivoPages.go('settings');"); await sleep(500);
    const afterChatSet = await ev("({ about: document.getElementById('setProfileAbout').value, items: document.querySelectorAll('#setMemoryList .mem-item').length, text: (document.querySelector('#setMemoryList .mem-text') || {}).textContent, kind: (document.querySelector('#setMemoryList .mem-kind') || {}).textContent })");
    check('A chat reply carrying memory updates shows the "Saved to memory" toast, refreshes the sidebar count, and syncs the Settings profile + memory list without another fetch',
      /Saved to memory: about/.test(chatMem.toast) && /everyday physics/.test(chatMem.toast) && chatMem.toastOn && chatMem.promptSub === '1 saved memory' && chatMem.about === 'Loves everyday physics examples.' && chatMem.memories === 1 &&
      afterChatSet.about === 'Loves everyday physics examples.' && afterChatSet.items === 1 && afterChatSet.text === 'Wants examples from everyday physics.' && afterChatSet.kind === 'Goal' && chatMem.state === 'idle',
      JSON.stringify({ chatMem, afterChatSet }));

    // 12. Flat audit on settings card (visible) + home prompt area
    const flatBad = [];
    const f1 = await ev(FLAT_AUDIT); if (f1.length) flatBad.push({ where: 'settings', bad: f1 });
    await ev("ZivoPages.go('tutor');"); await sleep(400);
    const f2 = await ev(FLAT_AUDIT); if (f2.length) flatBad.push({ where: 'home', bad: f2 });
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(220);
    const f3 = await ev(FLAT_AUDIT); if (f3.length) flatBad.push({ where: 'modal', bad: f3 });
    check('Sidebar prompt, profile modal and About you & memory card stay flat: no gradients, shadows, filters or backdrop blur on any element or pseudo-element outside the orb',
      flatBad.length === 0, JSON.stringify(flatBad));
    await ev("document.getElementById('profileClose').click();"); await sleep(180);

    // 13. Onboarding skip path on a fresh DB profile
    await send('Page.navigate', { url: 'about:blank' }); await sleep(120);
    py(CLEAN_PY);
    await load('light');
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(240);
    const skipBefore = await ev("({ skip: document.getElementById('profileSkipBtn').textContent, onb: ZivoProfile.state().profile.onboarded })");
    await ev("document.getElementById('profileSkipBtn').click()");
    await waitFor("document.getElementById('profileModal').hidden && ZivoProfile.state().profile.onboarded === true", 4000); await sleep(250);
    const skipAfter = await ev("({ hidden: document.getElementById('profileModal').hidden, toast: document.getElementById('toast').textContent, onb: ZivoProfile.state().profile.onboarded, name: ZivoProfile.state().profile.name, promptTitle: (document.querySelector('#profilePrompt .profile-prompt-title') || {}).textContent })");
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(220);
    const skipAgain = await ev("({ skip: document.getElementById('profileSkipBtn').textContent })");
    await ev("document.getElementById('profileSkipBtn').click();"); await sleep(200);
    const dbSkip = profileDb();
    check('Skipping onboarding saves only onboarded=true (no profile fields), closes the modal, changes the button to Close next time, and keeps the invite available',
      skipBefore.skip === 'Skip for now' && skipBefore.onb === false && skipAfter.hidden && /anytime in Settings/.test(skipAfter.toast) && skipAfter.onb === true && skipAfter.name === '' && skipAfter.promptTitle === 'Tell Zivo about you' &&
      skipAgain.skip === 'Close' && dbSkip.profile.onboarded === true && dbSkip.profile.name === '' && dbSkip.memories.length === 0,
      JSON.stringify({ skipBefore, skipAfter, skipAgain, dbSkip }));

    // 14. Mobile 390: drawer prompt opens modal, fits viewport, single-column rows
    await py(CLEAN_PY);
    await load('light', 390, 844, 2, true);
    await ev("document.getElementById('historyToggle').click();"); await waitFor("document.body.classList.contains('sidebar-drawer-open')", 2000); await sleep(420);
    const mobPrompt = await ev(`(() => { const p = document.getElementById('profilePrompt').getBoundingClientRect(), s = document.getElementById('historySidebar').getBoundingClientRect(); return { drawer: document.body.classList.contains('sidebar-drawer-open'), promptHidden: document.getElementById('profilePrompt').hidden,
      inside: p.left >= s.left && p.right <= Math.min(s.right, innerWidth) && p.top >= 0 && p.bottom <= innerHeight, title: (document.querySelector('#profilePrompt .profile-prompt-title') || {}).textContent, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()`);
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(420);
    const mobModal = await ev(`(() => { const ov = document.getElementById('profileModal'), pr = ov.querySelector('.profile-panel').getBoundingClientRect(); const row = getComputedStyle(ov.querySelector('.profile-row')); return { open: !ov.hidden, drawer: document.body.classList.contains('sidebar-drawer-open'), rect: [Math.round(pr.left), Math.round(pr.top), Math.round(pr.right), Math.round(pr.bottom)], vw: innerWidth, vh: innerHeight, cols: row.gridTemplateColumns.split(' ').length, focus: document.activeElement && document.activeElement.id, sw: document.documentElement.scrollWidth }; })()`);
    await shot('modal-mobile-light');
    const mobFlat = await ev(FLAT_AUDIT);
    check('390 px mobile: drawer shows the profile prompt inside the sidebar; opening it closes the drawer and shows a single-column dialog that fits the 390x844 viewport with no overflow and stays flat',
      mobPrompt.drawer && !mobPrompt.promptHidden && mobPrompt.inside && mobPrompt.title === 'Tell Zivo about you' && mobPrompt.sw <= mobPrompt.vw &&
      mobModal.open && !mobModal.drawer && mobModal.rect[0] >= 0 && mobModal.rect[1] >= 0 && mobModal.rect[2] <= mobModal.vw && mobModal.rect[3] <= mobModal.vh && mobModal.cols === 1 && mobModal.focus === 'profileNameInput' && mobModal.sw <= mobModal.vw && mobFlat.length === 0,
      JSON.stringify({ mobPrompt, mobModal, mobFlat }));
    await ev("document.getElementById('profileClose').click();"); await sleep(200);
    await ev("ZivoPages.go('settings');"); await sleep(650);
    await ev("document.getElementById('profileCard').scrollIntoView({ block: 'start' });"); await sleep(250);
    const mobSet = await ev("(() => { const c = document.getElementById('profileCard').getBoundingClientRect(); return { page: document.body.dataset.page, left: Math.round(c.left), right: Math.round(c.right), cols: getComputedStyle(document.querySelector('.set-profile-grid')).gridTemplateColumns.split(' ').length, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    const mobSetFlat = await ev(FLAT_AUDIT);
    await shot('settings-profile-mobile-light');
    check('390 px Settings: About you & memory card fits the viewport in a single column with the memory input row and stays flat',
      mobSet.page === 'settings' && mobSet.left >= 0 && mobSet.right <= mobSet.vw && mobSet.cols === 1 && mobSet.sw <= mobSet.vw && mobSetFlat.length === 0, JSON.stringify({ mobSet, mobSetFlat }));

    // 15. 280 px dark fold: drawer prompt + modal + settings fit
    await load('dark', 280, 653, 2, true);
    await ev("document.getElementById('historyToggle').click();"); await waitFor("document.body.classList.contains('sidebar-drawer-open')", 2000); await sleep(420);
    const foldPrompt = await ev("(() => { const p = document.getElementById('profilePrompt').getBoundingClientRect(); return { hidden: document.getElementById('profilePrompt').hidden, left: Math.round(p.left), right: Math.round(p.right), bottom: Math.round(p.bottom), vh: innerHeight, sw: document.documentElement.scrollWidth, vw: innerWidth, title: (document.querySelector('#profilePrompt .profile-prompt-title') || {}).textContent }; })()");
    await ev("document.getElementById('profilePromptBtn').click();"); await sleep(420);
    const foldModal = await ev("(() => { const pr = document.querySelector('.profile-panel').getBoundingClientRect(); return { open: !document.getElementById('profileModal').hidden, rect: [Math.round(pr.left), Math.round(pr.top), Math.round(pr.right), Math.round(pr.bottom)], vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, scrollable: (() => { const b = document.querySelector('.profile-body'); return b.scrollHeight >= b.clientHeight; })() }; })()");
    await shot('modal-fold-dark');
    const foldFlat = await ev(FLAT_AUDIT);
    await ev("document.getElementById('profileClose').click();"); await sleep(200);
    await ev("ZivoPages.go('settings');"); await sleep(650);
    await ev("document.getElementById('profileCard').scrollIntoView({ block: 'start' });"); await sleep(250);
    const foldSet = await ev("(() => { const c = document.getElementById('profileCard').getBoundingClientRect(); return { left: Math.round(c.left), right: Math.round(c.right), sw: document.documentElement.scrollWidth, vw: innerWidth, cols: getComputedStyle(document.querySelector('.set-profile-grid')).gridTemplateColumns.split(' ').length }; })()");
    const foldSetFlat = await ev(FLAT_AUDIT);
    await shot('settings-profile-fold-dark');
    check('280 px dark fold: drawer prompt, profile dialog (internally scrollable, inside the fold) and single-column Settings card all fit with dark flat surfaces',
      !foldPrompt.hidden && foldPrompt.left >= 0 && foldPrompt.right <= 280 && foldPrompt.bottom <= foldPrompt.vh && foldPrompt.sw <= foldPrompt.vw && foldPrompt.title === 'Tell Zivo about you' &&
      foldModal.open && foldModal.rect[0] >= 0 && foldModal.rect[1] >= 0 && foldModal.rect[2] <= 280 && foldModal.rect[3] <= 653 && foldModal.sw <= foldModal.vw && foldModal.scrollable && foldFlat.length === 0 &&
      foldSet.left >= 0 && foldSet.right <= foldSet.vw && foldSet.sw <= foldSet.vw && foldSet.cols === 1 && foldSetFlat.length === 0,
      JSON.stringify({ foldPrompt, foldModal, foldFlat, foldSet, foldSetFlat }));

    check('no uncaught page exceptions or console errors across profile and memory QA', errors.length === 0, errors.slice(0, 4).join(' | '));
    console.log('\nPROFILE MEMORY SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    py(CLEAN_PY);
    await closeTarget(); ws.close(); process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('PROFILE MEMORY QA FATAL', e);
    try { py(CLEAN_PY); } catch (err) {}
    try { await closeTarget(); } catch (err) {}
    try { if (ws) ws.close(); } catch (err) {}
    process.exit(2);
  }
})();
