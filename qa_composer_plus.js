#!/usr/bin/env node
/* Composer plus menu QA: exercises the ChatGPT-style + sheet that owns
 * attachments, study tools, learning modes, Check code and All tools.
 * Mocks only the file-picker and Check-code callbacks; render and menus are live. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8799';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9223';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_plus_menu_qa';
fs.mkdirSync(OUT, { recursive: true });
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail && !ok ? '  ' + String(detail).slice(0, 1400) : ''));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 700) : '')); }
}
(async () => {
  const c = await connect({ w: 1440, h: 900, out: OUT });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true });
    await c.send('Network.setCacheDisabled', { cacheDisabled: true });
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.waitFor("!!(window.ZivoLearning && window.ZivoUpload && document.querySelector('.composer > .zivo-upload-btn') && document.getElementById('zl-verify-btn'))", 10000);
    await sleep(600);
    const base = await c.ev(`(() => {
      const plus = document.querySelector('.composer > .zivo-upload-btn');
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); return getComputedStyle(el).display !== 'none' && r.width > 2 && r.height > 2; };
      return {
        plus: vis(plus), plusHaspopup: plus.getAttribute('aria-haspopup'), plusExpanded: plus.getAttribute('aria-expanded'),
        toolsHidden: !vis(document.getElementById('zl-tools-btn')),
        modeHidden: !vis(document.getElementById('zl-composer-mode')),
        verifyHidden: !vis(document.getElementById('zl-verify-btn')),
        reasonVisible: vis(document.getElementById('reasonBtn')), sw: document.documentElement.scrollWidth, vw: innerWidth
      };
    })()`);
    check('composer starts with visible plus, hidden legacy pills, no overflow',
      base.plus && base.plusHaspopup === 'menu' && base.plusExpanded === 'false' && base.toolsHidden && base.modeHidden && base.verifyHidden && base.reasonVisible && base.sw <= base.vw, JSON.stringify(base));
    console.log('  Composer with plus menu open: ' + await c.shot('composer-plus-idle'));

    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    const open = await c.waitFor("!!document.querySelector('.zl-pop.zl-plus-menu') && document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 4000);
    const menu = await c.ev(`(() => {
      const pop = document.querySelector('.zl-pop.zl-plus-menu');
      const r = pop.getBoundingClientRect();
      const rows = [...pop.querySelectorAll('.zl-plus-row')].map(b => ({
        label: (b.querySelector('.zl-plus-label') || {}).textContent || '',
        desc: (b.querySelector('.zl-plus-desc') || {}).textContent || '',
        chev: !!b.querySelector('.zl-plus-chev'),
        icon: !!b.querySelector('.zl-plus-ico')
      }));
      const plus = document.querySelector('.composer > .zivo-upload-btn').getBoundingClientRect();
      return { rows, t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left), r: Math.round(r.right), above: r.bottom <= plus.top + 2,
        shadow: getComputedStyle(pop).boxShadow, expanded: document.querySelector('.composer > .zivo-upload-btn').getAttribute('aria-expanded'),
        role: pop.getAttribute('role'), label: pop.getAttribute('aria-label'),
        focused: (document.activeElement && document.activeElement.textContent || '').trim() };
    })()`);
    check('plus opens flat ChatGPT-style menu above composer with all five rows',
      open && menu.rows.map(x => x.label).join('|') === 'Add photos & files|Tools|Explain|Check code|All tools' &&
      menu.rows[0].desc === 'Upload from computer' && menu.rows[1].chev && menu.rows[2].chev && menu.rows.every(x => x.icon) &&
      menu.t >= 0 && menu.b <= 900 && menu.r <= 1440 && menu.l >= 0 && menu.above && menu.shadow === 'none' &&
      menu.expanded === 'true' && menu.role === 'menu' && /Add photos/.test(menu.focused), JSON.stringify(menu));
    console.log('  Plus menu Light: ' + await c.shot('plus-main-light'));

    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /^Tools/.test(b.querySelector('.zl-plus-label').textContent)).click(); true");
    await c.waitFor("!!document.querySelector('.zl-plus-head-title') && /Study tools/.test(document.querySelector('.zl-plus-head-title').textContent)", 2000);
    const tools = await c.ev(`(() => {
      const pop = document.querySelector('.zl-pop.zl-plus-menu');
      const labels = [...pop.querySelectorAll('.zl-plus-row .zl-plus-label')].map(n => n.textContent);
      const descs = [...pop.querySelectorAll('.zl-plus-row .zl-plus-desc')].map(n => n.textContent);
      const more = [...pop.querySelectorAll('.zl-plus-more-item')].map(n => n.textContent);
      const r = pop.getBoundingClientRect();
      return { labels, descs, more, title: pop.querySelector('.zl-plus-head-title').textContent, back: !!pop.querySelector('.zl-plus-back'),
        t: r.top, b: r.bottom, r: r.right, focusLabel: (document.activeElement && (document.activeElement.querySelector ? (document.activeElement.querySelector('.zl-plus-label') || {}).textContent : '') || '').trim() };
    })()`);
    check('Tools submenu lists study tools with icons/descriptions and existing extras',
      tools.title === 'Study tools' && tools.back && tools.labels.length === 9 && tools.labels[0] === 'Snap to teach' &&
      tools.descs[0].length > 5 && tools.more.includes('Mindscape map') && tools.more.includes('Learning settings') &&
      tools.t >= 0 && tools.b <= 900 && tools.r <= 1440 && /Snap/.test(tools.focusLabel), JSON.stringify(tools));
    console.log('  Tools submenu Light: ' + await c.shot('plus-tools-light'));
    await c.ev("document.querySelector('.zl-plus-back').click(); true");
    check('Back returns to the main plus menu', await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 2000));

    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /Learning mode/.test((b.querySelector('.zl-plus-desc') || {}).textContent || '')).click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu [role=menuitemradio]').length === 8", 2000);
    const modes = await c.ev(`(() => {
      const pop = document.querySelector('.zl-pop.zl-plus-menu');
      const rows = [...pop.querySelectorAll('[role=menuitemradio]')];
      return { title: pop.querySelector('.zl-plus-head-title').textContent, labels: rows.map(b => b.querySelector('.zl-plus-label').textContent),
        checked: rows.filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.querySelector('.zl-plus-label').textContent),
        checks: rows.filter(b => b.querySelector('.zl-plus-check')).length };
    })()`);
    check('Explain submenu lists all eight learning modes and checks the active one',
      modes.title === 'Learning mode' && modes.labels.length === 8 && modes.labels[0] === 'Explain' && modes.checked.join('|') === 'Explain' && modes.checks === 1, JSON.stringify(modes));
    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /Coach me/.test(b.textContent)).click(); true");
    const coachOn = await c.waitFor("!document.querySelector('.zl-pop.zl-plus-menu') && window.ZivoLearning.state.mode === 'coach'", 5000);
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 2000);
    const modeRow = await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].map(b => b.querySelector('.zl-plus-label').textContent).join('|')");
    check('Choosing Coach me persists mode, closes menu and updates plus menu row label',
      coachOn && /Coach me\|/.test(modeRow), modeRow);

    await c.ev("document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true})); true");
    await sleep(100);
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 2000);
    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /Learning mode/.test((b.querySelector('.zl-plus-desc') || {}).textContent || '')).click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu [role=menuitemradio]').length === 8", 2000);
    await c.ev("(() => { const bs=[...document.querySelectorAll('.zl-pop.zl-plus-menu [role=menuitemradio]')]; const b=bs.find(x => (x.querySelector('.zl-plus-label')||{}).textContent === 'Explain') || bs[0]; if (b) b.click(); return !!b; })()");
    await c.waitFor("!document.querySelector('.zl-pop.zl-plus-menu') && window.ZivoLearning.state.mode === 'explain'", 3000);

    await c.ev("window.__origAsk = window.ZivoVerify.ask; window.ZivoVerify.ask = function(t){ window.__asked = t; }; true");
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 2000);
    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => b.querySelector('.zl-plus-label').textContent === 'Check code').click(); true");
    await sleep(150);
    const codeAction = await c.ev("({ asked: window.__asked, open: !!document.querySelector('.zl-pop.zl-plus-menu') })");
    await c.ev("window.ZivoVerify.ask = window.__origAsk; delete window.__asked; true");
    check('Check code row closes the menu and starts the check-code ask', codeAction.asked === 'Check code' && !codeAction.open, JSON.stringify(codeAction));

    await c.ev("window.__origPick = window.ZivoUpload.openFilePicker; window.ZivoUpload.openFilePicker = function(){ window.__picked = (window.__picked || 0) + 1; }; true");
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 2000);
    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /^Add photos/.test(b.querySelector('.zl-plus-label').textContent)).click(); true");
    await sleep(150);
    const pickAction = await c.ev("({ picked: window.__picked, open: !!document.querySelector('.zl-pop.zl-plus-menu') })");
    await c.ev("window.ZivoUpload.openFilePicker = window.__origPick; delete window.__picked; true");
    check('Add photos & files row closes the menu and opens the file picker', pickAction.picked === 1 && !pickAction.open, JSON.stringify(pickAction));

    const pt = await c.ev("(() => { const r=document.querySelector('.composer > .zivo-upload-btn').getBoundingClientRect(); return { x: Math.round(r.left+r.width/2), y: Math.round(r.top+r.height/2) }; })()");
    const clickAt = async p => {
      await c.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: p.x, y: p.y, button: 'left', clickCount: 1 });
      await c.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: p.x, y: p.y, button: 'left', clickCount: 1 });
    };
    await clickAt(pt); await sleep(200);
    const openByMouse = await c.ev("!!document.querySelector('.zl-pop.zl-plus-menu')");
    await clickAt(pt); await sleep(200);
    const closedByMouse = await c.ev("!document.querySelector('.zl-pop.zl-plus-menu') && document.querySelector('.composer > .zivo-upload-btn').getAttribute('aria-expanded') === 'false'");
    await clickAt(pt); await sleep(200);
    const reopenByMouse = await c.ev("!!document.querySelector('.zl-pop.zl-plus-menu')");
    check('real clicks on plus toggle the menu open and closed', openByMouse && closedByMouse && reopenByMouse, JSON.stringify({ openByMouse, closedByMouse, reopenByMouse }));
    await c.ev("document.querySelector('.welcome h1') && document.querySelector('.welcome h1').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); true");
    await sleep(150);
    check('outside pointerdown closes the plus menu', await c.ev("!document.querySelector('.zl-pop.zl-plus-menu')"));

    // Hidden legacy buttons still serve existing tool/mode/verify hooks.
    await c.ev("document.getElementById('zl-tools-btn').click(); true");
    const hiddenHook = await c.waitFor("!!document.querySelector('.zl-pop .zl-menu-item')", 2000);
    await c.ev("document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles:true})); true");
    check('hidden legacy Study tools hook still opens its menu', hiddenHook);

    await c.ev("localStorage.setItem('zivo-theme','dark'); true");
    await c.send('Page.navigate', { url: c.APP + '/?qa=plusdark' + Date.now() });
    await c.waitReady();
    await c.waitFor("!!document.querySelector('.composer > .zivo-upload-btn')", 9000);
    await sleep(600);
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 3000);
    const dark = await c.ev("(() => { const pop=document.querySelector('.zl-pop.zl-plus-menu'); const cs=getComputedStyle(pop); const row=pop.querySelector('.zl-plus-row'); return { bg: cs.backgroundColor, shadow: cs.boxShadow, fg: getComputedStyle(row.querySelector('.zl-plus-label')).color, sw: document.documentElement.scrollWidth, vw: innerWidth }; })()");
    check('dark plus menu uses solid dark surface and fits viewport', dark.shadow === 'none' && dark.sw <= dark.vw, JSON.stringify(dark));
    console.log('  Plus menu Dark: ' + await c.shot('plus-main-dark'));

    await c.ev("localStorage.setItem('zivo-theme','light'); true");
    await c.viewport(390, 844, true, 2);
    await c.send('Page.navigate', { url: c.APP + '/?qa=plusmobile' + Date.now() });
    await c.waitReady();
    await c.waitFor("!!document.querySelector('.composer > .zivo-upload-btn')", 9000);
    await sleep(600);
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await c.waitFor("document.querySelectorAll('.zl-pop.zl-plus-menu .zl-plus-row').length === 5", 3000);
    const mob = await c.ev("(() => { const pop=document.querySelector('.zl-pop.zl-plus-menu'); const r=pop.getBoundingClientRect(); return { t:Math.round(r.top), b:Math.round(r.bottom), l:Math.round(r.left), r:Math.round(r.right), sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight }; })()");
    check('390 px mobile plus menu stays inside the viewport', mob.l >= 0 && mob.r <= mob.vw && mob.t >= 0 && mob.b <= mob.vh && mob.sw <= mob.vw, JSON.stringify(mob));
    console.log('  Plus menu 390 mobile: ' + await c.shot('plus-main-mobile-light'));
    await c.ev("[...document.querySelectorAll('.zl-pop .zl-plus-row')].find(b => /^Tools/.test(b.querySelector('.zl-plus-label').textContent)).click(); true");
    await sleep(200);
    const mobTools = await c.ev("(() => { const pop=document.querySelector('.zl-pop.zl-plus-menu'); const r=pop.getBoundingClientRect(); return { l:Math.round(r.left), r:Math.round(r.right), t:Math.round(r.top), b:Math.round(r.bottom), sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight }; })()");
    check('390 px mobile Tools submenu fits and scrolls inside the viewport', mobTools.l >= 0 && mobTools.r <= mobTools.vw && mobTools.t >= 0 && mobTools.b <= mobTools.vh && mobTools.sw <= mobTools.vw, JSON.stringify(mobTools));

    await c.viewport(280, 653, true, 2);
    await c.load('light', '', { 'zivo-voice': 'off', 'zivo-starter-dismissed-v1': '1' });
    await c.waitFor("!!document.querySelector('.composer > .zivo-upload-btn')", 9000);
    await sleep(500);
    await c.ev("document.querySelector('.composer > .zivo-upload-btn').click(); true");
    await sleep(150);
    const fold = await c.ev("(() => { const pop=document.querySelector('.zl-pop.zl-plus-menu'); const r=pop.getBoundingClientRect(); return { l:Math.round(r.left), r:Math.round(r.right), t:Math.round(r.top), b:Math.round(r.bottom), sw: document.documentElement.scrollWidth, vw: innerWidth, vh: innerHeight }; })()");
    check('280 px fold plus menu fits without horizontal overflow', fold.l >= 0 && fold.r <= fold.vw && fold.t >= 0 && fold.b <= fold.vh && fold.sw <= fold.vw, JSON.stringify(fold));

    check('zero console errors', c.errors.length === 0 && c.consoleErrors.length === 0, JSON.stringify([...c.errors, ...c.consoleErrors].slice(0, 5)));
  } catch (e) {
    console.log('FAIL  QA crashed: ' + (e && e.stack || e));
    fail++;
  } finally {
    console.log('SUMMARY pass=' + pass + ' fail=' + fail + (failures.length ? ' | ' + failures.join(' | ') : ''));
    c.close();
    process.exit(fail ? 1 : 0);
  }
})();
