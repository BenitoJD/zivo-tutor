#!/usr/bin/env node
// Spoken voice picker QA: Settings > Voice & speaking lists the NeuTTS Mini 1 on-device
// voices for the selected voice language pack, saves tts_voice to the profile, resets
// cleanly when the voice language changes, shows the honest Hindi/Marathi fallback and
// Spanish voices, survives reload and fits desktop + 390px phone layouts with flat controls.
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8794';
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 3200))); if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1400) : '')); } }
async function api(path, opts) { const r = await fetch(APP + path, opts || {}); let d = null; try { d = await r.json(); } catch (e) {} return { status: r.status, data: d }; }
async function setPrefs(patch) { return api('/api/profile', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prefs: patch || {} }) }); }
async function readProfile() { const r = await api('/api/profile'); return (r.data && r.data.profile) || {}; }

(async () => {
  await setPrefs({ ui_language: 'en', voice_language: 'en', tts_voice: '' });
  const c = await connect({ out: '/tmp/zivo_voice_picker' });
  const { ev, waitFor, shot, errors, consoleErrors, netFail } = c;
  try {
    await c.load('light', '', { 'zivo-ui-language': 'en' });
    await c.waitFor("document.readyState === 'complete' && typeof state === 'string'", 12000);
    await c.sleep(350);
    await ev("navigatePage('settings')");
    const ready = await waitFor("document.body.dataset.page === 'settings' && document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2 && document.querySelector('#setVoiceRow [data-voice-choice=\"arthur\"]').classList.contains('is-selected')", 9000);
    await sleep(350);
    const packs = await api('/api/speech/packs');
    const packsOk = packs.status === 200 && packs.data && Array.isArray(packs.data.voices) && packs.data.voices.map(v => v.id).join(',') === 'arthur,nora,javier,valeria';
    const initial = await ev("({ title: [...document.querySelectorAll('#pageSettings .pg-card > .pg-card-title')].find(t => t.textContent === 'Voice') ? 'ok' : 'missing', choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), pressed: [...document.querySelectorAll('#setVoiceRow [data-voice-choice][aria-pressed=\"true\"]')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '', labels: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.textContent.replace(/\\s+/g, ' ').trim()) })");
    const prof0 = await readProfile();
    check('Settings > Voice shows the 2 English on-device voice choices, defaults to Arthur, and loads live voice packs from /api/speech/packs',
      ready && packsOk && initial.title === 'ok' && initial.choices.join(',') === 'arthur,nora' && initial.selected.join(',') === 'arthur' && initial.pressed.join(',') === 'arthur' &&
      /Using Arthur for spoken replies\./.test(initial.now) && initial.labels.every(l => /^Arthur|^Nora/.test(l)) &&
      prof0.voice_language === 'en' && prof0.tts_voice === '',
      JSON.stringify({ ready, packsOk, initial, prof0 }));

    await ev("document.querySelector('#setVoiceRow [data-voice-choice=\"nora\"]').click(); true");
    const noraToast = await waitFor("/Voice set to Nora/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    let profNora = {};
    for (let i = 0; i < 30; i++) { profNora = await readProfile(); if (profNora.tts_voice === 'nora') break; await sleep(120); }
    await sleep(180);
    const nora = await ev("({ selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), pressed: [...document.querySelectorAll('#setVoiceRow [data-voice-choice][aria-pressed=\"true\"]')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
    check('Choosing Nora saves tts_voice nora to the profile and updates the selected button, aria-pressed and current voice line',
      noraToast && profNora.voice_language === 'en' && profNora.tts_voice === 'nora' && nora.selected.join(',') === 'nora' && nora.pressed.join(',') === 'nora' && /Using Nora for spoken replies\./.test(nora.now),
      JSON.stringify({ noraToast, profNora, nora }));
    await shot('voice-picker-desktop-nora-light');

    // Change voice language to Hindi: there is no on-device Hindi voice yet, so choices are empty
    // and the honest English-voice fallback note shows with the saved voice cleared.
    await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'hi'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
    const hiToast = await waitFor("/Voice language: Hindi/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    let profHi = {};
    for (let i = 0; i < 30; i++) { profHi = await readProfile(); if (profHi.voice_language === 'hi' && profHi.tts_voice === '') break; await sleep(120); }
    const hiUiOk = await waitFor("document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 0 && !!document.getElementById('setVoiceFallback')", 6000);
    const hiUi = await ev("({ fallback: (document.getElementById('setVoiceFallback') || {}).textContent || '', now: (document.getElementById('setVoiceNow') || {}).textContent || '', aria: document.getElementById('setVoiceRow').getAttribute('aria-label') })");
    check('Switching to Hindi removes voice buttons, clears tts_voice, and explains the English voice fallback',
      hiToast && profHi.voice_language === 'hi' && profHi.tts_voice === '' && hiUiOk && /No Hindi voice is available yet/.test(hiUi.fallback) && hiUi.now === '' && /English voice/.test(hiUi.fallback) && !hiUi.aria,
      JSON.stringify({ hiToast, profHi, hiUiOk, hiUi }));

    // Spanish has native on-device voices: Javier (default) and Valeria.
    await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'es'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
    const esToast = await waitFor("/Voice language: Spanish/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    let profEs = {};
    for (let i = 0; i < 30; i++) { profEs = await readProfile(); if (profEs.voice_language === 'es' && profEs.tts_voice === '') break; await sleep(120); }
    const esUiOk = await waitFor("document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2 && document.querySelector('#setVoiceRow [data-voice-choice=\"javier\"]').classList.contains('is-selected')", 6000);
    const esUi = await ev("({ choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
    await ev("document.querySelector('#setVoiceRow [data-voice-choice=\"valeria\"]').click(); true");
    const valeriaToast = await waitFor("/Voice set to Valeria/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    let profValeria = {};
    for (let i = 0; i < 30; i++) { profValeria = await readProfile(); if (profValeria.voice_language === 'es' && profValeria.tts_voice === 'valeria') break; await sleep(120); }
    const valeriaUi = await ev("({ selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), pressed: [...document.querySelectorAll('#setVoiceRow [data-voice-choice][aria-pressed=\"true\"]')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
    check('Switching to Spanish shows Javier and Valeria voices, defaults to Javier, and Valeria saves under the Spanish pack',
      esToast && profEs.voice_language === 'es' && profEs.tts_voice === '' && esUiOk && esUi.choices.join(',') === 'javier,valeria' && esUi.selected.join(',') === 'javier' && /Using Javier for spoken replies\./.test(esUi.now) &&
      valeriaToast && profValeria.voice_language === 'es' && profValeria.voice_language === 'es' && profValeria.tts_voice === 'valeria' && valeriaUi.selected.join(',') === 'valeria' && valeriaUi.pressed.join(',') === 'valeria' && /Using Valeria for spoken replies\./.test(valeriaUi.now),
      JSON.stringify({ esToast, profEs, esUiOk, esUi, valeriaToast, profValeria, valeriaUi }));

    // Back to English, choose Nora, reload and confirm the saved voice restores.
    await ev("(() => { const s = document.getElementById('settingVoiceLanguage'); s.value = 'en'; s.dispatchEvent(new Event('change', { bubbles: true })); return true; })()");
    const enToast = await waitFor("/Voice language: English/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    const enUiOk = await waitFor("document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2 && document.querySelector('#setVoiceRow [data-voice-choice=\"arthur\"]').classList.contains('is-selected')", 6000);
    let profEn = {};
    for (let i = 0; i < 30; i++) { profEn = await readProfile(); if (profEn.voice_language === 'en' && profEn.tts_voice === '') break; await sleep(120); }
    await ev("document.querySelector('#setVoiceRow [data-voice-choice=\"nora\"]').click(); true");
    const noraToast2 = await waitFor("/Voice set to Nora/.test((document.getElementById('toast') || {}).textContent || '')", 6000);
    let profNora2 = {};
    for (let i = 0; i < 30; i++) { profNora2 = await readProfile(); if (profNora2.voice_language === 'en' && profNora2.tts_voice === 'nora') break; await sleep(120); }
    await c.load('light');
    await sleep(400);
    await ev("navigatePage('settings')");
    const reloadOk = await waitFor("document.body.dataset.page === 'settings' && document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2 && document.querySelector('#setVoiceRow [data-voice-choice=\"nora\"]').classList.contains('is-selected')", 9000);
    const reloadUi = await ev("({ choices: [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].map(b => b.dataset.voiceChoice), selected: [...document.querySelectorAll('#setVoiceRow [data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice), now: (document.getElementById('setVoiceNow') || {}).textContent || '' })");
    check('Returning to English restores both voices with Arthur selected, choosing Nora persists tts_voice nora, and reloading Settings restores Nora as the active voice',
      enToast && profEn.voice_language === 'en' && profEn.tts_voice === '' && enUiOk && noraToast2 && profNora2.voice_language === 'en' && profNora2.tts_voice === 'nora' &&
      reloadOk && reloadUi.choices.join(',') === 'arthur,nora' && reloadUi.selected.join(',') === 'nora' && /Using Nora for spoken replies\./.test(reloadUi.now),
      JSON.stringify({ enToast, profEn, enUiOk, noraToast2, profNora2, reloadOk, reloadUi }));

    // Flat audit and 390px phone fit.
    const flat = await ev("(() => { const bad = []; [...document.querySelectorAll('#setVoiceRow [data-voice-choice]')].forEach(e => { const cs = getComputedStyle(e); const b1 = getComputedStyle(e, '::before'); const b2 = getComputedStyle(e, '::after'); if ((cs.backgroundImage && cs.backgroundImage.indexOf('gradient') !== -1) || (cs.boxShadow && cs.boxShadow !== 'none') || (cs.filter && cs.filter !== 'none') || (b1.backgroundImage && b1.backgroundImage.indexOf('gradient') !== -1) || (b2.backgroundImage && b2.backgroundImage.indexOf('gradient') !== -1)) bad.push(e.dataset.voiceChoice); }); return { bad, bg: getComputedStyle(document.querySelector('#setVoiceRow [data-voice-choice]')).backgroundColor, shadow: getComputedStyle(document.querySelector('#setVoiceRow [data-voice-choice]')).boxShadow }; })()");
    await c.viewport(390, 844, true, 2);
    await c.load('light');
    await sleep(350);
    await ev("navigatePage('settings')");
    await waitFor("document.body.dataset.page === 'settings' && document.querySelectorAll('#setVoiceRow [data-voice-choice]').length === 2", 9000);
    await sleep(300);
    const mobile = await ev("(() => { const row = document.getElementById('setVoiceRow'), card = row.closest('.pg-card'); const rr = e => { const r = e.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }; }; return { vw: innerWidth, sw: document.documentElement.scrollWidth, row: rr(row), card: rr(card), choices: [...row.querySelectorAll('[data-voice-choice]')].map(b => ({ id: b.dataset.voiceChoice, r: rr(b) })), selected: [...row.querySelectorAll('[data-voice-choice].is-selected')].map(b => b.dataset.voiceChoice) }; })()");
    await shot('voice-picker-mobile-light');
    check('Voice picker stays flat (solid fill, no shadow, gradient or filter) and fits a 390px phone without horizontal overflow or clipping',
      flat.bad.length === 0 && flat.shadow === 'none' &&
      mobile.vw === 390 && mobile.sw <= mobile.vw + 2 && mobile.choices.length === 2 && mobile.selected.join(',') === 'nora' &&
      mobile.choices.every(b => b.r.l >= 8 && b.r.r <= mobile.vw - 8 && b.r.w >= 80 && b.r.h >= 44) && mobile.card.r <= mobile.vw,
      JSON.stringify({ flat, mobile }));

    const realErrors = errors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError/i.test(e));
    const realConsole = consoleErrors.filter(e => !/ERR_INTERNET|Failed to fetch|NetworkError|Load failed|AbortError|net::ERR/i.test(e));
    check('No uncaught page exceptions, console errors or failed API responses across voice picker QA',
      realErrors.length === 0 && realConsole.length === 0 && netFail.filter(x => /\/api\/speech\/packs|\/api\/profile/.test(x)).length === 0,
      JSON.stringify({ errors: realErrors.slice(0, 4), console: realConsole.slice(0, 4), netFail: netFail.filter(x => /\/api\/speech\/packs|\/api\/profile/.test(x)).slice(0, 4) }));
    console.log('\nVOICE PICKER SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + c.OUT);
    if (failures.length) console.log('Failures:\n - ' + failures.join('\n - '));
    try { await setPrefs({ voice_language: 'en', tts_voice: '' }); } catch (e) {}
    if (fail) process.exitCode = 1;
  } finally {
    c.close();
  }
})();
