#!/usr/bin/env node
/* Browser QA for the simple study shell (updated for the simplification pass).
 * Covers: first-run welcome, always-visible mic composer, Tools and Settings tiers,
 * answers rail and Listen toggle, Quick check and Flashcards overlays,
 * mobile layout and bottom nav, guest strip, deep page first screens,
 * real UI language switching and the trimmed landing page.
 * Usage: ZIVO_URL=http://127.0.0.1:8788 CDP_URL=http://127.0.0.1:9334 node qa_simple_study.js
 */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const { connect, sleep } = require('./qa_lib.js');

let passed = 0, failed = 0;
const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 500)));
  if (ok) passed++; else { failed++; failures.push(name); }
}

(async () => {
  const c = await connect({ out: '/tmp/zivo_simplified_shell_qa', w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    // Keep the first-run welcome checks deterministic even when the test
    // database already holds saved conversations; the history check below
    // mocks saved sessions explicitly.
    await c.send('Page.addScriptToEvaluateOnNewDocument', {
      source: `(() => {
        const orig = window.fetch;
        window.__zsQaOrigFetch = orig;
        window.fetch = function (input, init) {
          const u = String(input && input.url || input);
          if (/\\/api\\/sessions(?:\\?.*)?$/.test(u)) {
            return Promise.resolve(new Response(JSON.stringify({ ok: true, sessions: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
          }
          return orig.apply(this, arguments);
        };
      })();`
    });
    await c.load('light', '', { 'zivo-starter-dismissed': '1', 'zivo-speak-replies': '0' });
    const ready = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsSimple === "1" && !!document.getElementById("zsNewChatBtn")', 12000);
    await sleep(800);
    check('simplified shell boots', ready);

    const welcome = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const wrap = document.querySelector('.composer-wrap');
      return {
        firstRun: document.body.classList.contains('zs-first-run'),
        h1: document.querySelector('#welcome h1').textContent.replace(/\\s+/g, ' ').trim(),
        sub: document.querySelector('#welcome .welcome-sub').textContent,
        orbCaption: (document.getElementById('zsOrbCaption') || {}).textContent,
        chips: [...document.querySelectorAll('#welcome .suggestion')].filter(vis).map(b => b.textContent.trim()),
        artGone: document.querySelectorAll('#welcome .sug-art').length === 0,
        wrapInWelcome: wrap.parentElement.id === 'welcome' && getComputedStyle(wrap).position === 'static',
        navHidden: !vis(document.getElementById('zsChatRow')) && !vis(document.getElementById('reviewOpenBtn')) && !vis(document.getElementById('sideNavToolsBtn')),
        topClutterHidden: !vis(document.getElementById('zsSpeakBtn')) && !vis(document.getElementById('zsNewChatBtn')),
        mcqShortcut: vis(document.getElementById('zsMcqLink')) && document.getElementById('zsMcqLink').getAttribute('href') === '/mcq/',
        noModalOpen: !document.getElementById('guestLimitOverlay') || document.getElementById('guestLimitOverlay').hidden,
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('welcome asks one question with plain copy',
      welcome.firstRun && /What do you want to learn\?/.test(welcome.h1) &&
      welcome.sub === 'Type a question or tap the orb to talk.' && welcome.orbCaption === 'Tap to talk',
      JSON.stringify(welcome));
    check('welcome shows three plain chips and no photo cards',
      welcome.chips.length === 3 && welcome.artGone && welcome.chips[0] === 'Why is the sky blue?', JSON.stringify(welcome.chips));
    check('welcome groups the composer, shows the MCQ shortcut and hides empty chrome',
      welcome.wrapInWelcome && welcome.navHidden && welcome.topClutterHidden && welcome.mcqShortcut && welcome.noModalOpen, JSON.stringify(welcome));
    check('welcome has no horizontal overflow', !welcome.overflow);

    await c.ev(`(() => { const i = document.getElementById('input'); i.value = 'hello'; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
    await sleep(120);
    const typing = await c.ev(`(() => { const vis = id => { const e = document.getElementById(id); return !!e && getComputedStyle(e).display !== 'none'; }; return { send: vis('sendBtn'), mic: vis('zsMicBtn') }; })()`);
    check('composer keeps the mic visible while typing and shows Send', typing.send && typing.mic, JSON.stringify(typing));
    await c.ev(`(() => { const i = document.getElementById('input'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
    await sleep(100);
    const empty = await c.ev(`(() => { const vis = id => { const e = document.getElementById(id); return !!e && getComputedStyle(e).display !== 'none'; }; return { send: vis('sendBtn'), mic: vis('zsMicBtn') }; })()`);
    check('composer shows only the mic again when cleared', !empty.send && empty.mic, JSON.stringify(empty));

    const history = await c.ev(`(async () => {
      const orig = window.fetch;
      const now = new Date().toISOString();
      window.fetch = function (input, init) {
        const u = String(input && input.url || input);
        if (/\\/api\\/sessions(?:\\?.*)?$/.test(u)) {
          return Promise.resolve(new Response(JSON.stringify({ ok: true, sessions: [{ id: 'qa-history-1', title: 'Why does ice float?', preview: 'Ice is less dense.', message_count: 2, created_at: now, updated_at: now, pinned: false }] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        return orig.apply(this, arguments);
      };
      await loadHistorySessions();
      await new Promise(r => setTimeout(r, 150));
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
      const item = document.querySelector('#historyList .history-item');
      const out = {
        firstRun: document.body.classList.contains('zs-first-run'),
        listVis: vis(document.getElementById('historyList')),
        searchVis: vis(document.getElementById('historySearch')),
        itemText: item ? item.textContent.replace(/\\s+/g, ' ').trim() : '',
        micVis: vis(document.getElementById('zsMicBtn'))
      };
      window.fetch = orig;
      return out;
    })()`);
    check('saved history shows in the main chat sidebar and keeps the mic available',
      !history.firstRun && history.listVis && history.searchVis && /Why does ice float\\?/.test(history.itemText) && history.micVis, JSON.stringify(history));
    await c.shot('welcome-desktop.png');

    await c.ev(`window.ZivoStudyChat.openTool('tools')`);
    await sleep(700);
    const tools = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); return getComputedStyle(el).display !== 'none' && r.width > 2 && r.height > 2; };
      const host = document.getElementById('pageTools');
      return {
        tiles: [...host.querySelectorAll('.zs-tool-tile b')].map(b => b.textContent),
        tileArt: [...host.querySelectorAll('.zs-tool-tile-art img')].map(im => ({ ok: vis(im), src: im.getAttribute('src') || '' })),
        headerArt: !!host.querySelector('.tools-page-art img') && vis(host.querySelector('.tools-page-art img')),
        sectionsClosed: !vis(host.querySelector('.tools-sections')),
        moreBtn: (host.querySelector('#zsToolsMoreBtn') || {}).textContent,
        refreshVis: [...document.querySelectorAll('#pageTools .page-actions button')].some(b => /refresh/i.test(b.textContent) && vis(b)),
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('Tools opens with five illustrated tiles',
      JSON.stringify(tools.tiles) === JSON.stringify(['Review', 'Notes', 'Diagrams', 'Practice', 'File share']) &&
      tools.tileArt.length === 5 && tools.tileArt.every(a => a.ok && /\/site\/assets\/tools\//.test(a.src)) && tools.headerArt &&
      tools.sectionsClosed && tools.moreBtn === 'More tools' && !tools.refreshVis && !tools.overflow,
      JSON.stringify(tools));
    await c.ev(`document.getElementById('zsToolsMoreBtn').click()`);
    await sleep(200);
    const toolsOpen = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); return getComputedStyle(el).display !== 'none' && r.width > 2 && r.height > 2; };
      const s = document.querySelector('#pageTools .tools-sections');
      return {
        vis: !!s && getComputedStyle(s).display !== 'none',
        label: document.getElementById('zsToolsMoreBtn').textContent,
        artImgs: s ? [...s.querySelectorAll('.side-nav-art img')].filter(vis).length : 0
      };
    })()`);
    check('More tools reveals the full illustrated gallery', toolsOpen.vis && toolsOpen.label === 'Fewer tools' && toolsOpen.artImgs >= 20, JSON.stringify(toolsOpen));

    await c.ev(`window.ZivoStudyChat.openTool('settings')`);
    await sleep(1000);
    const settings = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); return getComputedStyle(el).display !== 'none' && r.width > 2 && r.height > 2; };
      const host = document.getElementById('pageSettings');
      const cards = [...host.querySelectorAll('.set-grid > .pg-card')];
      return {
        visible: cards.filter(vis).map(c => (c.querySelector('.pg-card-title') || {}).textContent),
        hidden: cards.filter(c => !vis(c)).map(c => (c.querySelector('.pg-card-title') || {}).textContent),
        nav: [...host.querySelectorAll('.zs-set-nav-btn')].map(b => b.textContent),
        moreBtn: host.querySelector('.zs-set-more-btn').textContent,
        sizeChips: [...host.querySelectorAll('.zs-size-chip')].map(b => b.textContent),
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('Settings shows five Everyday cards and hides advanced ones',
      JSON.stringify(settings.visible) === JSON.stringify(['Appearance', 'Language', 'Voice', 'Account', 'About you & memory']) &&
      settings.hidden.length === 8 && settings.nav.length === 5 && settings.moreBtn === 'More settings' && settings.sizeChips.length === 4 && !settings.overflow,
      JSON.stringify(settings));
    await c.ev(`document.querySelector('.zs-set-more-btn').click()`);
    await sleep(400);
    const settingsOpen = await c.ev(`(() => { const host = document.getElementById('pageSettings'); return { visCount: [...host.querySelectorAll('.set-grid > .pg-card')].filter(c => getComputedStyle(c).display !== 'none').length, navCount: host.querySelectorAll('.zs-set-nav-btn').length, label: host.querySelector('.zs-set-more-btn').textContent }; })()`);
    check('More settings reveals the rest with matching nav', settingsOpen.visCount === 13 && settingsOpen.navCount === 13 && settingsOpen.label === 'Show fewer settings', JSON.stringify(settingsOpen));
    await c.shot('settings-desktop.png');

    await c.viewport(390, 844, true, 1);
    await c.load('light', '', { 'zivo-starter-dismissed': '1', 'zivo-speak-replies': '0' });
    await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsSimple === "1"', 12000);
    await sleep(800);
    const mobileWelcome = await c.ev(`(() => { const wrap = document.querySelector('.composer-wrap'); const r = wrap.getBoundingClientRect(); return { parent: wrap.parentElement.id, bottom: Math.round(r.bottom), overflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()`);
    check('mobile welcome fits the composer above the fold', mobileWelcome.parent === 'welcome' && mobileWelcome.bottom <= 844 && !mobileWelcome.overflow, JSON.stringify(mobileWelcome));
    await c.shot('welcome-mobile.png');

    await c.ev(`(() => { window.hideWelcome(); return true; })()`);
    await sleep(500);
    const mobileChat = await c.ev(`(() => {
      const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return cs.display !== 'none' && r.width > 2 && r.height > 2; };
      const wrap = document.querySelector('.composer-wrap'); const wr = wrap.getBoundingClientRect();
      const tb = document.getElementById('zsMobileTabBar'); const tr = tb ? tb.getBoundingClientRect() : null;
      return {
        composerBack: wrap.parentElement === document.body && getComputedStyle(wrap).position === 'fixed',
        tabbarVis: vis(tb), tabbarLabel: tb ? tb.querySelector('[data-zs-tab="tutor"] span').textContent : '',
        newChatVis: vis(document.getElementById('zsNewChatBtn')), speakLabelVis: vis(document.querySelector('.zs-speak-label')),
        gap: tr ? Math.round(tr.top - wr.bottom) : -999,
        overflow: document.documentElement.scrollWidth > innerWidth + 1
      };
    })()`);
    check('mobile chat shows bottom nav, New chat and a gap above it',
      mobileChat.composerBack && mobileChat.tabbarVis && mobileChat.tabbarLabel === 'Chat' && mobileChat.newChatVis && mobileChat.speakLabelVis && mobileChat.gap >= 4 && !mobileChat.overflow,
      JSON.stringify(mobileChat));

    const guest = await c.ev(`(async () => {
      const orig = window.fetch;
      const mock = guest => { window.fetch = function (url, opts) { if (String(url).indexOf('/api/auth/me') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, auth_enabled: true, authenticated: false, guest }), { status: 200, headers: { 'Content-Type': 'application/json' } })); return orig.apply(this, arguments); }; };
      mock({ active: true, chat_turns: { remaining: 6, limit: 6 }, remaining_seconds: 1190 });
      await window.ZivoStudyChat.refreshGuest();
      const strip = document.getElementById('zsGuestStrip');
      const active = { hidden: strip.hidden, text: strip.textContent.replace(/\\s+/g, ' ').trim() };
      mock({ active: false, reason: 'messages', chat_turns: { remaining: 0, limit: 6 }, remaining_seconds: 600 });
      await window.ZivoStudyChat.refreshGuest();
      const ended = { hidden: strip.hidden, text: strip.textContent.replace(/\\s+/g, ' ').trim(), composerVis: getComputedStyle(document.querySelector('.composer')).display, blocked: document.body.classList.contains('zs-guest-blocked'), overlayHidden: document.getElementById('guestLimitOverlay').hidden };
      window.fetch = orig;
      return { active, ended };
    })()`);
    check('guest sees an upfront inline strip and an inline end card, never a modal',
      !guest.active.hidden && /6 questions/.test(guest.active.text) &&
      !guest.ended.hidden && /used your free guest preview/.test(guest.ended.text) && guest.ended.composerVis === 'none' && guest.ended.blocked && guest.ended.overlayHidden,
      JSON.stringify(guest));
    await c.ev(`window.ZivoStudyChat.openTool('tutor')`);
    await sleep(400);
    await c.ev(`(() => { document.body.classList.remove('zs-guest-blocked'); const c = document.querySelector('.composer'); if (c) c.style.display = ''; return true; })()`);

    const qc = await c.ev(`(async () => {
      const t = document.getElementById('thread');
      const row = document.createElement('div'); row.className = 'msg ai'; row.dataset.messageId = '4242'; row.dataset.question = 'Why is the sky blue?';
      const b = document.createElement('div'); b.className = 'ai-body'; const tx = document.createElement('div'); tx.className = 'ai-text';
      tx.textContent = 'Sunlight reaches the air and tiny molecules scatter blue light more than red, so the sky looks blue. This is called Rayleigh scattering. '.repeat(2);
      b.appendChild(tx); row.appendChild(b); t.appendChild(row);
      window.ZivoStudyChat.refreshRails();
      const orig = window.fetch;
      window.fetch = function (url, opts) {
        if (String(url).indexOf('/api/study/next_questions') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, questions: ['What is another example?', 'How does this connect to light?'] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (String(url).indexOf('/api/study/flashcards') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, title: 'Sky cards', cards: [{ front: 'Why is the sky blue?', back: 'Blue light scatters most.' }, { front: 'What scatters light?', back: 'Tiny air molecules.' }] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (String(url).indexOf('/api/study/quick_check_answer') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, correct: true, correct_answer: 0, explanation: 'Blue scatters most.' }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (String(url).indexOf('/api/study/quick_check') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, check_id: 'c1', question: 'Why is the sky blue?', options: ['Blue scatters most', 'Sun is blue', 'Water', 'Air is blue'] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        return orig.apply(this, arguments);
      };
      window.ZivoStudyChat.quickCheckFromLatest();
      await new Promise(r => setTimeout(r, 500));
      const ov = document.getElementById('zsToolOverlay');
      const before = { open: !ov.hidden, actionsHidden: ov.querySelector('.zs-panel-actions').hidden, opts: ov.querySelectorAll('.zs-option').length, labelled: !!ov.getAttribute('aria-labelledby') };
      ov.querySelector('.zs-option').click();
      await new Promise(r => setTimeout(r, 500));
      const after = { actionsVisible: !ov.querySelector('.zs-panel-actions').hidden, fbClass: ov.querySelector('.zs-feedback').className, focusOnFeedback: document.activeElement === ov.querySelector('.zs-feedback') };
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      await new Promise(r => setTimeout(r, 120));
      const closed = { overlayHidden: ov.hidden, focusRestored: document.activeElement && /Quick check/.test(document.activeElement.textContent || '') };
      window.fetch = orig;
      return { before, after, closed };
    })()`);
    check('Quick check gates its action until answered and returns focus on close',
      qc.before.open && qc.before.actionsHidden && qc.before.opts === 4 && qc.before.labelled &&
      qc.after.actionsVisible && /is-correct/.test(qc.after.fbClass) && qc.after.focusOnFeedback && qc.closed.overlayHidden && qc.closed.focusRestored,
      JSON.stringify(qc));


    // Where the quick check left the fake answer row: rail, Listen toggle, Flashcards.
    const rail = await c.ev(`(async () => {
      const row = document.querySelector('#thread .msg.ai[data-message-id="4242"]');
      window.ZivoStudyChat.refreshRails();
      await new Promise(r => setTimeout(r, 120));
      const stickLabels = row ? [...row.querySelectorAll('.zs-stick-row > .zs-action')].map(b => b.textContent) : [];
      const nextBlock = row ? !!row.querySelector('.zs-block.zs-next') : false;
      const nextMore = row && row.querySelector('.zs-next-more') ? row.querySelector('.zs-next-more').textContent : '';
      const listenBtn = row ? row.querySelector('[data-zs-action="listen"]') : null;
      if (!listenBtn) return { stickLabels, nextBlock, nextMore, listen: 'missing' };
      const origTts = window.ZivoEta ? window.ZivoEta.ttsAsync : null;
      const origClient = window.ZivoClientTTS;
      if (window.ZivoEta) window.ZivoEta.ttsAsync = function () { return new Promise(function () {}); };
      window.ZivoClientTTS = null;
      listenBtn.click();
      await new Promise(r => setTimeout(r, 80));
      const speaking = { text: listenBtn.textContent, cls: listenBtn.className, stopVis: !document.getElementById('zsStopSpeak').hidden };
      listenBtn.click();
      await new Promise(r => setTimeout(r, 80));
      const stopped = { text: listenBtn.textContent, cls: listenBtn.className, stopHidden: document.getElementById('zsStopSpeak').hidden };
      if (window.ZivoEta) window.ZivoEta.ttsAsync = origTts;
      window.ZivoClientTTS = origClient;
      // Flashcards overlay (mocked endpoint)
      const origFetch = window.fetch;
      window.fetch = function (url, opts) {
        if (String(url).indexOf('/api/study/flashcards') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, title: 'Sky cards', cards: [{ front: 'Why is the sky blue?', back: 'Blue light scatters most.' }, { front: 'What scatters light?', back: 'Tiny air molecules.' }] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        if (String(url).indexOf('/api/study/next_questions') >= 0) return Promise.resolve(new Response(JSON.stringify({ ok: true, questions: ['What is another example?', 'How does this connect to light?'] }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        return origFetch.apply(this, arguments);
      };
      const fbtn = row.querySelector('[data-zs-action="flashcards"]');
      fbtn.click();
      await new Promise(r => setTimeout(r, 500));
      const ov = document.getElementById('zsToolOverlay');
      const fc1 = ov.querySelector('.zs-flashcard');
      const deck = { open: !ov.hidden, card: fc1 ? fc1.textContent.replace(/\\s+/g, ' ').trim().slice(0, 80) : '' };
      if (fc1) fc1.click();
      await new Promise(r => setTimeout(r, 80));
      const gradeBtns = [...ov.querySelectorAll('.zs-grade-row button')].map(b => b.textContent);
      const gotIt = ov.querySelector('.zs-grade-row .zs-btn-primary');
      if (gotIt) gotIt.click();
      await new Promise(r => setTimeout(r, 120));
      const fc2 = ov.querySelector('.zs-flashcard');
      const second = fc2 ? fc2.textContent.replace(/\\s+/g, ' ').trim().slice(0, 80) : '';
      if (fc2) fc2.click();
      await new Promise(r => setTimeout(r, 80));
      const gotIt2 = ov.querySelector('.zs-grade-row .zs-btn-primary');
      if (gotIt2) gotIt2.click();
      await new Promise(r => setTimeout(r, 150));
      const complete = ov.querySelector('.zs-question') ? ov.querySelector('.zs-question').textContent : '';
      const doneBtn = ov.querySelector('.zs-panel-actions .zs-btn-primary');
      const doneFocus = document.activeElement === doneBtn;
      if (doneBtn) doneBtn.click();
      await new Promise(r => setTimeout(r, 80));
      window.fetch = origFetch;
      return { stickLabels, nextBlock, nextMore, speaking, stopped, deck, gradeBtns, second, complete, doneFocus, closed: ov.hidden };
    })()`);
    check('answer rail shows Listen first class and keeps questions on the newest answer',
      rail.stickLabels.includes('Listen') && rail.nextBlock && rail.nextMore === 'New questions', JSON.stringify(rail));
    check('Listen toggles to Stop and restores when stopped',
      rail.speaking && rail.speaking.text === 'Stop' && /is-speaking/.test(rail.speaking.cls) && rail.speaking.stopVis && rail.stopped.text === 'Listen' && !/is-speaking/.test(rail.stopped.cls) && rail.stopped.stopHidden, JSON.stringify(rail));
    check('Flashcards flips, grades and completes with a focused Done button',
      rail.deck.open && /Why is the sky blue/.test(rail.deck.card) && JSON.stringify(rail.gradeBtns) === JSON.stringify(['Again', 'Got it']) && /What scatters light/.test(rail.second) && rail.complete === 'Deck complete.' && rail.doneFocus && rail.closed,
      JSON.stringify(rail));

    // Deep pages: Progress, Today, Vocabulary, Help, Review redirect
    await c.ev(`window.ZivoStudyChat.openTool('progress')`);
    await c.waitFor("!!document.querySelector('#pageProgress .zs-more-tools') || !!document.querySelector('#pageProgress .pg-empty')", 9000);
    await sleep(250);
    const progress = await c.ev(`(() => { const h = document.getElementById('pageProgress'); const d = h.querySelector('.zs-more-tools'); return { hasDetails: !!d, closed: d ? !d.open : false, summary: d ? d.querySelector('summary').textContent : '', moved: d ? d.querySelectorAll('.pg-card, .pg-progress-top, .pg-progress-bottom').length : 0, overflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()`);
    check('Progress shows the main cards and folds the rest behind More about my progress',
      progress.hasDetails && progress.closed && progress.summary === 'More about my progress' && progress.moved >= 3 && !progress.overflow, JSON.stringify(progress));

    await c.ev(`window.ZivoStudyChat.openTool('today')`);
    await c.waitFor("!!document.querySelector('#pageToday .pg-card')", 9000);
    await sleep(300);
    const today = await c.ev(`(() => { const h = document.getElementById('pageToday'); const vis = e => !!e && getComputedStyle(e).display !== 'none'; return { statsRemoved: !h.querySelector('.pg-stats'), quickGone: ![...h.querySelectorAll('.pg-card-title')].some(t => /Quick starts/i.test(t.textContent)), mcqHidden: !vis(document.getElementById('todayStartSessionBtn')), focusFirst: (h.querySelector('.pg-card-title') || {}).textContent === "Today's focus", overflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()`);
    check('Today leads with focus and drops stats, quick starts and the MCQ button',
      today.statsRemoved && today.quickGone && today.mcqHidden && today.focusFirst && !today.overflow, JSON.stringify(today));

    await c.ev(`window.ZivoStudyChat.openTool('vocabulary')`);
    await c.waitFor("!!document.getElementById('vpTermInput') || !!document.querySelector('#pageVocabulary .pg-empty')", 9000);
    await sleep(300);
    const vocab = await c.ev(`(() => { const h = document.getElementById('pageVocabulary'); return { statsRemoved: !h.querySelector('.pg-stats'), helperGone: !/Make words stick/.test(h.textContent), translitHidden: document.getElementById('vpTranslit') ? document.getElementById('vpTranslit').hidden : false, addForm: !!document.getElementById('vpTermInput'), list: !!document.getElementById('vpList'), overflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()`);
    check('Vocabulary leads with add word and the list, dropping stats and helpers',
      vocab.statsRemoved && vocab.helperGone && vocab.translitHidden && vocab.addForm && vocab.list && !vocab.overflow, JSON.stringify(vocab));

    await c.ev(`window.ZivoStudyChat.openTool('help')`);
    await c.waitFor("!!document.querySelector('#pageHelp .pg-card .help-link')", 6000);
    await sleep(300);
    const help = await c.ev(`(() => { const h = document.getElementById('pageHelp'); const ds = [...h.querySelectorAll('details.zs-more-tools')]; const visible = document.body.innerText; const quickCard = h.querySelector('.pg-card'); return { quickLinks: quickCard ? quickCard.querySelectorAll('.help-link').length : 0, detailsCount: ds.length, allClosed: ds.length >= 2 && ds.every(d => !d.open), statusSummary: ds[0] ? ds[0].querySelector('summary').textContent : '', techVisible: /TinyASR|NeuTTS|PostgreSQL|Pi tutor|WebAssembly/.test(visible), hasDataControls: !!h.querySelector('button'), overflow: document.documentElement.scrollWidth > innerWidth + 1 }; })()`);
    check('Help shows four plain answers and folds system status and guides',
      help.quickLinks === 4 && help.allClosed && help.statusSummary === 'System status' && !help.techVisible && !help.overflow, JSON.stringify(help));

    await c.ev(`window.navigatePage('review')`);
    await sleep(500);
    const reviewRedirect = await c.ev(`({ overlayOpen: !document.getElementById('reviewOverlay').hidden, page: document.body.dataset.page })`);
    check('Review always opens the calm focused overlay, never the legacy page',
      reviewRedirect.overlayOpen && reviewRedirect.page !== 'review', JSON.stringify(reviewRedirect));
    await c.ev(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))`);
    await sleep(250);

    // UI language switching in Settings applies to shell and core cards.
    await c.ev(`window.ZivoStudyChat.openTool('settings')`);
    await sleep(900);
    const i18n = await c.ev(`(async () => {
      const sel = document.getElementById('settingUILanguage');
      if (!sel) return { changed: false };
      sel.value = 'es'; sel.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise(r => setTimeout(r, 1500));
      const es = {
        lang: window.ZivoI18n ? window.ZivoI18n.current() : '',
        h1: document.querySelector('#welcome h1').textContent.replace(/\\s+/g, ' ').trim(),
        sub: document.querySelector('#welcome .welcome-sub').textContent,
        orb: document.getElementById('zsOrbCaption').textContent,
        chat: (document.querySelector('#zsChatRow .zs-side-label') || {}).textContent,
        read: (document.querySelector('#zsSpeakBtn .zs-speak-label') || {}).textContent,
        cards: [...document.querySelectorAll('#pageSettings .set-grid > .pg-card')].filter(x => getComputedStyle(x).display !== 'none').map(x => (x.querySelector('.pg-card-title') || {}).textContent),
        nav: [...document.querySelectorAll('#pageSettings .zs-set-nav-btn')].map(b => b.textContent),
        more: (document.querySelector('#pageSettings .zs-set-more-btn') || {}).textContent
      };
      sel.value = 'en'; sel.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise(r => setTimeout(r, 900));
      return { changed: true, es, reset: document.querySelector('#welcome h1').textContent.replace(/\\s+/g, ' ').trim() };
    })()`);
    check('Choosing Español translates the shell, Tools tiles and Everyday Settings cards',
      i18n.changed && i18n.es.lang === 'es' && /¿Qué quieres aprender\?/.test(i18n.es.h1) && /Escribe una pregunta/.test(i18n.es.sub) && i18n.es.orb === 'Toca para hablar' && i18n.es.chat === 'Chat' && i18n.es.read === 'Leer en voz alta' &&
      JSON.stringify(i18n.es.cards) === JSON.stringify(['Apariencia', 'Idioma', 'Voz', 'Cuenta', 'Sobre ti y memoria']) && JSON.stringify(i18n.es.nav) === JSON.stringify(['Apariencia', 'Idioma', 'Voz', 'Cuenta', 'Sobre ti y memoria']) && i18n.es.more === 'Más ajustes' && /What do you want to learn\?/.test(i18n.reset),
      JSON.stringify(i18n));

    // Landing page: physically trimmed to hero, sample, pricing, FAQ, final CTA.
    await c.viewport(1440, 900, false, 1);
    await c.send('Page.navigate', { url: process.env.ZIVO_URL + '/site/' });
    await sleep(1200);
    const landing = await c.ev(`({ screens: +(document.documentElement.scrollHeight / innerHeight).toFixed(1), sections: [...document.querySelectorAll('main > section')].map(s => s.id || s.className).join(','), overflow: document.documentElement.scrollWidth > innerWidth + 1 })`);
    check('landing page is physically trimmed to five sections and about four screens',
      landing.screens <= 5.5 && /sample,pricing,faqs/.test(landing.sections) && !landing.overflow, JSON.stringify(landing));

    check('no runtime errors', c.errors.length === 0 && c.consoleErrors.length === 0, JSON.stringify(c.errors.concat(c.consoleErrors)).slice(0, 400));
  } finally {
    c.close();
  }
  console.log('\n' + passed + ' passed, ' + failed + ' failed');
  if (failed) { console.log('Failures:\n - ' + failures.join('\n - ')); process.exit(1); }
})().catch(e => { console.error('FAIL', e); process.exit(1); });
