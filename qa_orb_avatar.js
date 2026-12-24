#!/usr/bin/env node
/* Orb account avatars QA: signed-in B avatar uses the live Tide Lens / Moon-tide orb canvas
 * in the sidebar and Account page with the initial overlay, reacts to theme, keeps guest neutral,
 * fits at 390 px and raises no console errors. */
const { connect, sleep } = require('./qa_lib.js');

let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }

async function main() {
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_orb_avatar_qa' });
  const { ev } = c;
  try {
    await c.load('light');
    await ev("try{const m=document.getElementById('starterSkipBtn'); if(m) m.click();}catch(e){} true");
    await sleep(200);
    const signedIn = "(() => { authAccountState = {loaded:true, loading:false, authenticated:true, auth_enabled:true, guest_access:false, guest:null, error:'', user:{name:'Benito', email:'benito@example.com'}}; renderSidebarAccount(); renderAuthAccount(); return true; })()";
    await ev(signedIn);
    await c.waitFor("(() => { const a=document.querySelector('.sidebar-account-avatar.is-orb-avatar'); const cv=a && a.querySelector('canvas.orb-avatar-canvas'); return !!a && !!cv && cv.clientWidth >= 30 && orbCanvases.indexOf(cv) >= 0 && !!document.querySelector('.sidebar-account-avatar.is-orb-avatar .orb-avatar-initial'); })()", 5000);
    await sleep(500);
    const sidebarLight = await ev("(() => { const a=document.querySelector('.sidebar-account-avatar.is-orb-avatar'); const cv=a.querySelector('canvas.orb-avatar-canvas'); const init=a.querySelector('.orb-avatar-initial'); const r=cv.getBoundingClientRect(); const cs=getComputedStyle(a); const ci=getComputedStyle(init); return { text:a.textContent, cls:a.className, canvas:!!cv, hasOrbClass:cv.classList.contains('orb-canvas'), inLoop:orbCanvases.indexOf(cv) >= 0, running:orbLoopRunning, rect:[Math.round(r.width),Math.round(r.height)], bg:cs.backgroundColor, color:ci.color, weight:ci.fontWeight, size:ci.fontSize, hidden:a.offsetParent === null }; })()");
    check('Signed-in sidebar avatar uses the live Tide Lens orb canvas with the user initial',
      sidebarLight.text === 'B' && sidebarLight.cls.includes('sidebar-account-avatar') && sidebarLight.cls.includes('is-orb-avatar') && sidebarLight.canvas && sidebarLight.hasOrbClass && sidebarLight.inLoop && sidebarLight.running && sidebarLight.rect[0] === 30 && sidebarLight.rect[1] === 30 && sidebarLight.bg === 'rgba(0, 0, 0, 0)' && sidebarLight.color === 'rgb(255, 255, 255)' && sidebarLight.weight === '700' && sidebarLight.size === '13px' && sidebarLight.hidden === false,
      JSON.stringify(sidebarLight));

    await ev("setThemeChoice('dark')");
    await c.waitFor("document.documentElement.dataset.theme === 'dark'", 4000);
    await sleep(500);
    const sidebarDark = await ev("(() => { const a=document.querySelector('.sidebar-account-avatar.is-orb-avatar'); const cv=a.querySelector('canvas.orb-avatar-canvas'); const init=a.querySelector('.orb-avatar-initial'); return { theme:document.documentElement.dataset.theme, color:getComputedStyle(init).color, filter:getComputedStyle(cv).filter, inLoop:orbCanvases.indexOf(cv) >= 0 }; })()");
    check('Dark theme switches the avatar orb to Moon-tide with a readable ink-navy initial and soft glow',
      sidebarDark.theme === 'dark' && sidebarDark.color === 'rgb(15, 27, 73)' && /drop-shadow/.test(sidebarDark.filter) && sidebarDark.inLoop,
      JSON.stringify(sidebarDark));

    await ev("setThemeChoice('light')");
    await c.waitFor("document.documentElement.dataset.theme === 'light'", 4000);
    await sleep(350);
    const setAccount = "(() => { accountPageState.data = {auth_enabled:true, authenticated:true, user:{name:'Benito', email:'benito@example.com'}, workspace_is_default:true, workspace:'public', day:'2026-12-24', ready:true, metrics:{}}; accountPageState.loaded=true; accountPageState.loading=false; accountPageState.error=''; accountPageState.llm=null; navigatePage('account', {noFocus:true}); renderAccountPage(); return true; })()";
    await ev(setAccount);
    await c.waitFor("(() => { const a=document.querySelector('.acct-avatar.is-orb-avatar'); const cv=a && a.querySelector('canvas.orb-avatar-canvas'); return document.body.dataset.page === 'account' && !!a && !!cv && cv.clientWidth === 48 && orbCanvases.indexOf(cv) >= 0; })()", 5000);
    await sleep(500);
    const accountLight = await ev("(() => { const a=document.querySelector('.acct-avatar.is-orb-avatar'); const cv=a.querySelector('canvas.orb-avatar-canvas'); const init=a.querySelector('.orb-avatar-initial'); const r=cv.getBoundingClientRect(); return { text:a.textContent, cls:a.className, canvas:!!cv, inLoop:orbCanvases.indexOf(cv) >= 0, rect:[Math.round(r.width),Math.round(r.height)], bg:getComputedStyle(a).backgroundColor, color:getComputedStyle(init).color, size:getComputedStyle(init).fontSize, avatarCount:document.querySelectorAll('#pageAccount .acct-avatar.is-orb-avatar').length }; })()");
    check('Account page signed-in avatar uses the same orb material and 48 px initial mark',
      accountLight.text === 'B' && accountLight.cls.includes('acct-avatar') && accountLight.cls.includes('is-orb-avatar') && accountLight.canvas && accountLight.inLoop && accountLight.rect[0] === 48 && accountLight.rect[1] === 48 && accountLight.bg === 'rgba(0, 0, 0, 0)' && accountLight.color === 'rgb(255, 255, 255)' && accountLight.size === '20px' && accountLight.avatarCount === 1,
      JSON.stringify(accountLight));

    await ev("setThemeChoice('dark')");
    await c.waitFor("document.documentElement.dataset.theme === 'dark'", 4000);
    await sleep(400);
    const accountDark = await ev("(() => { const a=document.querySelector('.acct-avatar.is-orb-avatar'); const cv=a.querySelector('canvas.orb-avatar-canvas'); const init=a.querySelector('.orb-avatar-initial'); return { theme:document.documentElement.dataset.theme, color:getComputedStyle(init).color, filter:getComputedStyle(cv).filter, inLoop:orbCanvases.indexOf(cv) >= 0 }; })()");
    check('Account page avatar follows the Dark theme with the Moon-tide material',
      accountDark.theme === 'dark' && accountDark.color === 'rgb(15, 27, 73)' && /drop-shadow/.test(accountDark.filter) && accountDark.inLoop,
      JSON.stringify(accountDark));

    const guest = "(() => { authAccountState = {loaded:true, loading:false, authenticated:false, auth_enabled:true, guest_access:true, guest:{active:true, remaining_seconds:900, chat_turns:{remaining:4}}, error:'', user:null}; renderSidebarAccount(); return true; })()";
    await ev(guest);
    await sleep(300);
    const guestState = await ev("(() => { const a=document.querySelector('#sidebarAccount .sidebar-account-avatar'); return { text:a.textContent, cls:a.className, canvas:!!a.querySelector('canvas'), bg:getComputedStyle(a).backgroundColor, guestRow:document.getElementById('sidebarAccount').classList.contains('is-guest') }; })()");
    check('Guest preview avatar stays neutral and does not mount an orb canvas',
      guestState.text === 'G' && guestState.guestRow && guestState.cls.includes('is-guest') === false && guestState.cls.indexOf('is-orb-avatar') < 0 && guestState.canvas === false && guestState.bg !== 'rgba(0, 0, 0, 0)',
      JSON.stringify(guestState));

    await c.viewport(390, 844, true, 3);
    await c.load('dark');
    await ev("try{const m=document.getElementById('starterSkipBtn'); if(m) m.click();}catch(e){} true");
    await sleep(200);
    await ev(signedIn);
    await sleep(500);
    const mobile = await ev("(() => ({ vw:innerWidth, docW:document.documentElement.scrollWidth, avatar:document.querySelector('.sidebar-account-avatar.is-orb-avatar').getBoundingClientRect().toJSON(), canvases:orbCanvases.filter(c=>c.isConnected).length }))()");
    check('Signed-in mobile layout keeps the orb avatar attached at 30 px with no horizontal overflow',
      mobile.docW <= mobile.vw + 1 && mobile.avatar.width === 30 && mobile.avatar.height === 30 && mobile.canvases >= 1,
      JSON.stringify(mobile));

    check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
    check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
    check('no failed network requests', c.netFail.filter(x => !/progress\?/.test(x) && !/\/api\/progress/.test(x)).length === 0, c.netFail.join(' | ').slice(0, 400));
    console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
    c.close();
    process.exit(fail ? 1 : 0);
  } catch (e) {
    console.error('QA FATAL', e);
    try { c.close(); } catch (err) {}
    process.exit(2);
  }
}
main();
