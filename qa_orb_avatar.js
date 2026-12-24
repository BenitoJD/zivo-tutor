#!/usr/bin/env node
/* Flat account avatars QA: signed-in B badge is a solid flat ink disc in the sidebar
 * and Account page with the initial, no orb canvas/gradient/glow, reacts to theme,
 * keeps guest neutral, fits at 390 px and raises no console errors. */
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
    await c.waitFor("!!document.querySelector('.sidebar-account-avatar.is-flat-avatar')", 5000);
    await sleep(180);
    const sidebarLight = await ev("(() => { const a=document.querySelector('.sidebar-account-avatar.is-flat-avatar'); const r=a.getBoundingClientRect(); const cs=getComputedStyle(a); return { text:a.textContent, cls:a.className, tag:a.tagName, canvas:!!a.querySelector('canvas'), rect:[Math.round(r.width),Math.round(r.height)], bg:cs.backgroundColor, bgImg:cs.backgroundImage, color:cs.color, weight:cs.fontWeight, size:cs.fontSize, shadow:cs.boxShadow, textShadow:cs.textShadow, filter:cs.filter, hidden:a.offsetParent === null, orbAvatars:document.querySelectorAll('.is-orb-avatar').length }; })()");
    check('Signed-in sidebar avatar is a flat solid ink disc with the user initial and no orb canvas or gloss',
      sidebarLight.text === 'B' && sidebarLight.cls.includes('sidebar-account-avatar') && sidebarLight.cls.includes('is-flat-avatar') && sidebarLight.tag === 'SPAN' && sidebarLight.canvas === false &&
      sidebarLight.rect[0] === 30 && sidebarLight.rect[1] === 30 && sidebarLight.bg === 'rgb(13, 13, 13)' && sidebarLight.bgImg === 'none' &&
      sidebarLight.color === 'rgb(255, 255, 255)' && sidebarLight.weight === '700' && sidebarLight.size === '13px' && sidebarLight.shadow === 'none' &&
      sidebarLight.textShadow === 'none' && sidebarLight.filter === 'none' && sidebarLight.hidden === false && sidebarLight.orbAvatars === 0,
      JSON.stringify(sidebarLight));

    await ev("setThemeChoice('dark')");
    await c.waitFor("document.documentElement.dataset.theme === 'dark'", 4000);
    await sleep(220);
    const sidebarDark = await ev("(() => { const a=document.querySelector('.sidebar-account-avatar.is-flat-avatar'); const cs=getComputedStyle(a); return { theme:document.documentElement.dataset.theme, bg:cs.backgroundColor, bgImg:cs.backgroundImage, color:cs.color, shadow:cs.boxShadow, textShadow:cs.textShadow, filter:cs.filter, canvas:!!a.querySelector('canvas') }; })()");
    check('Dark theme switches the sidebar badge to a flat light disc with dark text and no glow',
      sidebarDark.theme === 'dark' && sidebarDark.bg === 'rgb(236, 236, 236)' && sidebarDark.bgImg === 'none' && sidebarDark.color === 'rgb(23, 23, 23)' &&
      sidebarDark.shadow === 'none' && sidebarDark.textShadow === 'none' && sidebarDark.filter === 'none' && sidebarDark.canvas === false,
      JSON.stringify(sidebarDark));

    await ev("setThemeChoice('light')");
    await c.waitFor("document.documentElement.dataset.theme === 'light'", 4000);
    await sleep(180);
    const setAccount = "(() => { accountPageState.data = {auth_enabled:true, authenticated:true, user:{name:'Benito', email:'benito@example.com'}, workspace_is_default:true, workspace:'public', day:'2026-12-24', ready:true, metrics:{}}; accountPageState.loaded=true; accountPageState.loading=false; accountPageState.error=''; accountPageState.llm=null; navigatePage('account', {noFocus:true}); renderAccountPage(); return true; })()";
    await ev(setAccount);
    await c.waitFor("document.body.dataset.page === 'account' && !!document.querySelector('#pageAccount .acct-avatar.is-flat-avatar')", 5000);
    await sleep(160);
    const accountLight = await ev("(() => { const a=document.querySelector('#pageAccount .acct-avatar.is-flat-avatar'); const r=a.getBoundingClientRect(); const cs=getComputedStyle(a); return { text:a.textContent, cls:a.className, tag:a.tagName, canvas:!!a.querySelector('canvas'), rect:[Math.round(r.width),Math.round(r.height)], bg:cs.backgroundColor, bgImg:cs.backgroundImage, color:cs.color, size:cs.fontSize, weight:cs.fontWeight, shadow:cs.boxShadow, textShadow:cs.textShadow, filter:cs.filter, avatarCount:document.querySelectorAll('#pageAccount .acct-avatar.is-flat-avatar').length }; })()");
    check('Account page signed-in avatar is the same 48 px flat ink disc with a 20 px initial',
      accountLight.text === 'B' && accountLight.cls.includes('acct-avatar') && accountLight.cls.includes('is-flat-avatar') && accountLight.tag === 'DIV' && accountLight.canvas === false &&
      accountLight.rect[0] === 48 && accountLight.rect[1] === 48 && accountLight.bg === 'rgb(13, 13, 13)' && accountLight.bgImg === 'none' &&
      accountLight.color === 'rgb(255, 255, 255)' && accountLight.size === '20px' && accountLight.weight === '700' &&
      accountLight.shadow === 'none' && accountLight.textShadow === 'none' && accountLight.filter === 'none' && accountLight.avatarCount === 1,
      JSON.stringify(accountLight));

    await ev("setThemeChoice('dark')");
    await c.waitFor("document.documentElement.dataset.theme === 'dark'", 4000);
    await sleep(180);
    const accountDark = await ev("(() => { const a=document.querySelector('#pageAccount .acct-avatar.is-flat-avatar'); const cs=getComputedStyle(a); return { theme:document.documentElement.dataset.theme, bg:cs.backgroundColor, bgImg:cs.backgroundImage, color:cs.color, shadow:cs.boxShadow, filter:cs.filter, canvas:!!a.querySelector('canvas') }; })()");
    check('Account page avatar follows the Dark theme with the flat light disc and dark initial',
      accountDark.theme === 'dark' && accountDark.bg === 'rgb(236, 236, 236)' && accountDark.bgImg === 'none' && accountDark.color === 'rgb(23, 23, 23)' &&
      accountDark.shadow === 'none' && accountDark.filter === 'none' && accountDark.canvas === false,
      JSON.stringify(accountDark));

    const guest = "(() => { authAccountState = {loaded:true, loading:false, authenticated:false, auth_enabled:true, guest_access:true, guest:{active:true, remaining_seconds:900, chat_turns:{remaining:4}}, error:'', user:null}; renderSidebarAccount(); return true; })()";
    await ev(guest);
    await sleep(220);
    const guestState = await ev("(() => { const a=document.querySelector('#sidebarAccount .sidebar-account-avatar'); const cs=getComputedStyle(a); return { text:a.textContent, cls:a.className, canvas:!!a.querySelector('canvas'), bg:cs.backgroundColor, bgImg:cs.backgroundImage, shadow:cs.boxShadow, guestRow:document.getElementById('sidebarAccount').classList.contains('is-guest') }; })()");
    check('Guest preview avatar stays neutral and does not mount an orb canvas or flat signed-in badge',
      guestState.text === 'G' && guestState.guestRow && guestState.cls.includes('is-guest') === false && guestState.cls.indexOf('is-flat-avatar') < 0 && guestState.canvas === false &&
      guestState.bg !== 'rgba(0, 0, 0, 0)' && guestState.bgImg === 'none' && guestState.shadow === 'none',
      JSON.stringify(guestState));

    await c.viewport(390, 844, true, 3);
    await c.load('dark');
    await ev("try{const m=document.getElementById('starterSkipBtn'); if(m) m.click();}catch(e){} true");
    await sleep(200);
    await ev(signedIn);
    await sleep(260);
    const mobile = await ev("(() => { const a=document.querySelector('.sidebar-account-avatar.is-flat-avatar'); const r=a.getBoundingClientRect(); return { vw:innerWidth, docW:document.documentElement.scrollWidth, avatar:[Math.round(r.width),Math.round(r.height)], canvas:a.querySelector('canvas') ? 1 : 0, orbAvatars:document.querySelectorAll('.is-orb-avatar, .orb-avatar-canvas').length }; })()");
    check('Signed-in mobile layout keeps the flat avatar at 30 px with no horizontal overflow or orb canvases',
      mobile.docW <= mobile.vw + 1 && mobile.avatar[0] === 30 && mobile.avatar[1] === 30 && mobile.canvas === 0 && mobile.orbAvatars === 0,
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
