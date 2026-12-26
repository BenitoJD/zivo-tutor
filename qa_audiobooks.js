#!/usr/bin/env node
/* Audiobooks QA: page shell, create flow, progressive chapters, player, transcript/study detail,
   quick check, Range playback, downloads, delete confirm, dark mobile layout and zero console errors. */
const fs = require('fs');
const path = require('path');
const cp = require('child_process');
const { connect, sleep } = require('./qa_lib.js');

const ROOT = __dirname;
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }

const SEED = `
import base64, io, json, math, os, shutil, struct, wave
import history_db, audiobooks, tenant

history_db.init_db(force=True)
tenant.activate('public', None)
with history_db._connect() as conn:
    conn.execute('TRUNCATE TABLE audiobooks RESTART IDENTITY CASCADE')
root = audiobooks.book_dir('public', 1).parent
shutil.rmtree(str(root), ignore_errors=True)

def tone_wav(sec=20.0, rate=24000):
    frames = bytearray()
    n = int(rate * sec)
    for i in range(n):
        val = int(6000 * math.sin(2 * math.pi * 330 * i / rate))
        frames.extend(struct.pack('<h', val))
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(bytes(frames))
    return base64.b64encode(buf.getvalue()).decode('ascii')

AUDIO = tone_wav(20.0)
def fake_synth(text, *, voice, lang, speed=1.0):
    return {'audio_b64': AUDIO, 'adur': 20.0, 'key': 'qa-%d' % len(text)}

audiobooks.synthesize_text = fake_synth

verbatim_src = (
    '## Rain\\n\\nRain forms when water vapor cools and condenses into tiny droplets inside clouds. ' * 3 +
    '\\n\\n## Snow\\n\\nSnow forms when water vapor freezes into ice crystals inside cold clouds high above. ' * 3
)
built = audiobooks.build_chapters(verbatim_src, title_hint='How Weather Works')
book1 = audiobooks.create_book(title='How Weather Works', source_kind='text', source_label='Pasted text', mode='verbatim',
                               language='en', voice='Mia', chapters=built['chapters'])
audiobooks.run_build(book1['id'], None)

study_reply = {
    'intro': 'In this short chapter you follow water as it rises and cools in the sky.',
    'narration': 'Evaporation happens when liquid water gains energy and becomes water vapor. ' * 2,
    'recap': 'Water rises as vapor, cools into droplets and falls again as precipitation.',
    'key_terms': [{'term': 'Evaporation', 'definition': 'Liquid water changing into water vapor.'}],
    'check': {'question': 'What drives evaporation?', 'options': ['Heat from the sun', 'Cold ice', 'Strong wind', 'Moonlight'],
              'answer': 0, 'explanation': 'Heat gives water molecules enough energy to become vapor.'},
}
def fake_study(prompt, **kwargs):
    return {'text': json.dumps(study_reply)}
audiobooks.study_architect = fake_study
study_src = 'Evaporation, condensation and precipitation move water through the sky and back to the ground again. ' * 5
built2 = audiobooks.build_chapters(study_src, title_hint='The Water Cycle')
book2 = audiobooks.create_book(title='The Water Cycle', source_kind='text', source_label='Pasted text', mode='study',
                               language='en', voice='Mia', chapters=built2['chapters'])
audiobooks.run_build(book2['id'], None)

active_src = (
    '## First half\\n\\nThe first half of this book explains how clouds form from rising moist air and tiny dust particles. ' * 2 +
    '\\n\\n## Second half\\n\\nThe second half explains how rain, snow and hail fall from heavy clouds back to the land and sea. ' * 2
)
built3 = audiobooks.build_chapters(active_src, title_hint='Clouds in Progress')
book3 = audiobooks.create_book(title='Clouds in Progress', source_kind='text', source_label='Pasted text', mode='verbatim',
                               language='en', voice='Mia', chapters=built3['chapters'])
audiobooks.update_book(book3['id'], status='synthesizing', progress=0)
audiobooks.synthesize_chapter(book3['id'], 0, None)
audiobooks.update_book(book3['id'], status='synthesizing', progress=50)
final3 = audiobooks.get_book(book3['id'])
print(json.dumps({'ready': book1['id'], 'study': book2['id'], 'active': book3['id'],
                  'active_book': final3, 'titles': [book1['title'], book2['title'], book3['title']]}))
`;

function seedDb(script) {
  return cp.execFileSync(path.join(ROOT, '.venv/bin/python'), ['-c', script], {
    cwd: ROOT,
    env: Object.assign({}, process.env, {
      ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test',
      ZIVO_AUDIOBOOK_DIR: process.env.ZIVO_AUDIOBOOK_DIR || '/tmp/zivo_ci/audiobooks'
    }),
    encoding: 'utf8'
  }).trim();
}

function cardFor(title) {
  return `[...document.querySelectorAll('#abBookList .ab-book')].find(c => (c.querySelector('.ab-book-title')||{}).textContent === ${JSON.stringify(title)})`;
}

async function main() {
  fs.mkdirSync(process.env.ZIVO_AUDIOBOOK_DIR || '/tmp/zivo_ci/audiobooks', { recursive: true });
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_audiobooks_qa' });
  const { ev, send } = c;
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  // Leave any previous page first so its pagehide position save lands before the seed reset.
  await send('Page.navigate', { url: 'about:blank' });
  await sleep(350);
  const seed = JSON.parse(seedDb(SEED).split('\n').filter(l => l.startsWith('{')).pop());
  const dismissGuide = async () => {
    await c.ev("(() => { const b = document.getElementById('profileSkipBtn'); if (b && b.offsetParent !== null) b.click(); return true; })()").catch(() => {});
    const p = await c.ev("(() => { const m = document.getElementById('profileModal'); if (m && !m.hidden) { m.hidden = true; } return m ? m.hidden : true; })()").catch(() => true);
    await sleep(200);
    return p;
  };
  await c.load('light', '', { 'zivo-starter-dismissed-v1': '1' });
  await c.waitFor("!!window.ZivoAudiobooks && typeof state === 'string'", 8000);
  await ev("document.querySelector('.side-nav-item[data-page-link=\"audiobooks\"]').click()");
  const booted = await c.waitFor("document.body.dataset.page === 'audiobooks' && window.ZivoAudiobooks && ZivoAudiobooks.state().loaded && !!document.querySelector('.ab-studio')", 10000);
  check('Audiobooks page opens from the sidebar and loads the library', booted);
  await sleep(250);

  const shell = await ev(`(() => { const st = ZivoAudiobooks.state(); return {
    navActive: document.querySelector('.side-nav-item[data-page-link=audiobooks]').classList.contains('is-active'),
    title: (document.querySelector('#pageAudiobooks .page-title')||{}).textContent,
    tabs: document.querySelectorAll('.ab-tab').length,
    modes: document.querySelectorAll('.ab-mode').length,
    cards: document.querySelectorAll('#abBookList .ab-book').length,
    titles: [...document.querySelectorAll('#abBookList .ab-book-title')].map(n => n.textContent),
    createBtn: !!document.getElementById('abCreateBtn'),
    cleanupToggle: !!document.getElementById('abCleanupToggle'),
    lang: !!document.getElementById('abLangSelect'), voice: !!document.getElementById('abVoiceSelect'),
    voiceOptions: (document.getElementById('abVoiceSelect')||{options:[]}).options.length,
    docScroll: document.documentElement.scrollWidth, vw: innerWidth
  }; })()`);
  check('shell has 3 source tabs, 2 narration modes, voice pickers, AI clean-up toggle and seeded library without overflow',
    shell.navActive && shell.title === 'Audiobooks' && shell.tabs === 3 && shell.modes === 2 && shell.cards === 3 &&
    shell.titles.includes('How Weather Works') && shell.titles.includes('The Water Cycle') && shell.titles.includes('Clouds in Progress') &&
    shell.createBtn && shell.cleanupToggle && shell.lang && shell.voice && shell.voiceOptions >= 1 && shell.docScroll <= shell.vw + 1, JSON.stringify(shell));
  await c.shot('audiobooks_library_light');

  const cards = await ev(`(() => {
    const info = {};
    for (const card of document.querySelectorAll('#abBookList .ab-book')) {
      const t = (card.querySelector('.ab-book-title')||{}).textContent;
      info[t] = { meta: (card.querySelector('.ab-book-meta')||{}).textContent, row: (card.querySelector('.ab-book-meta-row')||{}).textContent, badges: [...card.querySelectorAll('.ab-badge')].map(b => b.textContent), bar: !!card.querySelector('.ab-bar-fill'), actions: [...card.querySelectorAll('.ab-book-actions button')].map(b => b.textContent) };
    }
    return info;
  })()`);
  check('library cards show narration mode, chapter progress, ready state and actions',
    /Read as written/.test(cards['How Weather Works'].meta) && /2 of 2 chapters/.test(cards['How Weather Works'].row) &&
    cards['How Weather Works'].badges.includes('Ready') && cards['How Weather Works'].actions.includes('Listen') &&
    cards['The Water Cycle'].badges.includes('Study edition') && /1 of 1 chapter/.test(cards['The Water Cycle'].row) &&
    /1 of 2 chapters/.test(cards['Clouds in Progress'].row) && cards['Clouds in Progress'].bar &&
    cards['Clouds in Progress'].badges.includes('Narrating'), JSON.stringify(cards));

  // Create panel validation and the pasted-text path (POST response intercepted so no live speech synthesis is needed).
  await ev("document.getElementById('abCreateBtn').click()");
  await sleep(120);
  const noFile = await ev("({ err: ZivoAudiobooks.state().createError, text: (document.getElementById('abCreateStatus')||{}).textContent, busy: ZivoAudiobooks.state().createBusy })");
  check('Create without choosing a file shows an inline validation message', /Choose a file/.test(noFile.err) && /Choose a file/.test(noFile.text) && !noFile.busy, JSON.stringify(noFile));
  await ev("document.querySelectorAll('.ab-tab')[1].click()");
  await c.waitFor("!!document.getElementById('abTextInput')", 2000);
  await ev("(() => { const ta = document.getElementById('abTextInput'); ta.value = 'short'; ta.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('abCreateBtn').click(); })()");
  await sleep(120);
  const tooShort = await ev("({ err: ZivoAudiobooks.state().createError, docScroll: document.documentElement.scrollWidth <= innerWidth + 1 })");
  check('Pasting too little text is caught before any request', /few sentences/.test(tooShort.err) && tooShort.docScroll, JSON.stringify(tooShort));
  await ev(`(async () => {
    window.__abOrigFetch = window.fetch.bind(window);
    window.__abCreatePayload = null;
    await fetch('/api/audiobooks/${seed.active}').then(r => r.json()).then(d => { window.__abActiveBook = d.book; });
    window.fetch = function (url, opts) {
      if (String(url) === '/api/audiobooks' && opts && String(opts.method).toUpperCase() === 'POST') {
        window.__abCreatePayload = JSON.parse(opts.body || '{}');
        return Promise.resolve(new Response(JSON.stringify({ ok: true, book: window.__abActiveBook, job_id: 'qa-job', status: 'queued' }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
      }
      return window.__abOrigFetch(url, opts);
    };
  })()`);
  await ev(`(() => {
    const ta = document.getElementById('abTextInput');
    ta.value = 'Clouds form when moist air rises, cools, and its water vapor condenses around tiny particles. '.repeat(4);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    const title = document.getElementById('abTitleInput');
    title.value = 'Clouds in Progress'; title.dispatchEvent(new Event('input', { bubbles: true }));
    document.getElementById('abCreateBtn').click();
  })()`);
  const playerOpened = await c.waitFor("ZivoAudiobooks.state().view === 'player' && !!document.getElementById('abPlayBtn') && ZivoAudiobooks.state().book && ZivoAudiobooks.state().book.id === " + seed.active, 8000);
  const createPayload = await ev("({ payload: window.__abCreatePayload, book: ZivoAudiobooks.state().book, progress: (document.getElementById('abProgressCopy') || document.querySelector('.ab-progress-copy') || {}).textContent, note: (document.querySelector('.ab-player-note') || {}).textContent, chapters: [...document.querySelectorAll('#abChapters .ab-chapter-row')].map(r => ({ text: r.textContent, waiting: r.classList.contains('is-waiting') })) })");
  await ev("window.fetch = window.__abOrigFetch");
  check('pasted text creates an audiobook, opens its player and shows live chapter progress',
    playerOpened && createPayload.payload && createPayload.payload.source_kind === 'text' && createPayload.payload.mode === 'verbatim' &&
    (createPayload.payload.cleanup === 'ai' || createPayload.payload.cleanup === 'off') &&
    createPayload.payload.title === 'Clouds in Progress' && /Clouds form/.test(createPayload.payload.text || '') &&
    createPayload.book.status === 'synthesizing' && createPayload.chapters.length === 2 && !createPayload.chapters[0].waiting && createPayload.chapters[1].waiting &&
    /Narrating chapter 2 of 2/.test(createPayload.note || '') && /1 of 2 chapters ready/.test(createPayload.progress || ''), JSON.stringify(createPayload).slice(0, 900));
  await c.shot('audiobooks_player_progress_light');
  await ev("document.getElementById('abBackBtn').click()");
  await c.waitFor("ZivoAudiobooks.state().view === 'library' && !!document.querySelector('.ab-studio')", 4000);
  await sleep(200);

  // Open the finished verbatim audiobook and exercise playback, seek, speed, sleep timer and persistence.
  await ev(`(() => { const card = ${cardFor('How Weather Works')}; card.querySelector('.ab-book-actions .pg-btn.is-primary').click(); })()`);
  const readyOpen = await c.waitFor(`ZivoAudiobooks.state().view === 'player' && ZivoAudiobooks.state().book && ZivoAudiobooks.state().book.id === ${seed.ready} && document.querySelectorAll('#abChapters .ab-chapter-row').length === 2`, 8000);
  const player = await ev(`(() => { const st = ZivoAudiobooks.state(); return {
    title: (document.querySelector('.ab-player-title')||{}).textContent,
    meta: (document.querySelector('.ab-player-meta')||{}).textContent,
    cover: !!document.querySelector('.ab-cover.is-large'),
    chapters: [...document.querySelectorAll('#abChapters .ab-chapter-row')].map(r => r.textContent),
    downloads: [...document.querySelectorAll('#abDownloadsCard .ab-download-link')].map(a => ({ href: a.getAttribute('href'), label: a.textContent })),
    transport: ['abPlayBtn','abBack15','abFwd15','abSeek','abSpeedSel','abSleepSel','abCurTime','abDurTime'].every(id => !!document.getElementById(id)),
    noOverflow: document.documentElement.scrollWidth <= innerWidth + 1
  }; })()`);
  check('player shows title, chapters, transport controls and both download links',
    readyOpen && player.title === 'How Weather Works' && /Read as written/.test(player.meta) && player.cover && player.chapters.length === 2 &&
    player.downloads.length === 2 && player.downloads[0].href.indexOf('/download?format=m4b') > 0 && player.downloads[1].href.indexOf('/download?format=zip') > 0 &&
    player.transport && player.noOverflow, JSON.stringify(player).slice(0, 800));
  await c.shot('audiobooks_player_light');

  await ev("document.getElementById('abPlayBtn').click()");
  const playing = await c.waitFor("ZivoAudiobooks.state().playing === true && ZivoAudiobooks.state().audioTime > 0.25", 6000);
  const playUi = await ev("({ label: document.getElementById('abPlayBtn').getAttribute('aria-label'), cur: (document.getElementById('abCurTime')||{}).textContent, state: (() => { const s = ZivoAudiobooks.state(); return { playing: s.playing, t: s.audioTime, chapter: s.audioChapter, prepared: s.preparedIndex }; })() })");
  check('play starts real chapter audio and updates the transport', playing && playUi.label === 'Pause' && playUi.state.chapter === 0 && playUi.state.prepared === 0 && playUi.state.t > 0.25, JSON.stringify(playUi));
  await ev("document.getElementById('abFwd15').click()");
  await sleep(200);
  const skipped = await ev("({ t: ZivoAudiobooks.state().audioTime, cur: (document.getElementById('abCurTime')||{}).textContent })");
  await ev("document.getElementById('abBack15').click()");
  await sleep(200);
  const skippedBack = await ev("({ t: ZivoAudiobooks.state().audioTime })");
  check('skip forward and back move the chapter playhead', skipped.t > 10 && skippedBack.t < 2, JSON.stringify({ skipped, skippedBack }));
  await sleep(350);
  await ev("(() => { const sp = document.getElementById('abSpeedSel'); sp.value = '1.5'; sp.dispatchEvent(new Event('change', { bubbles: true })); const sl = document.getElementById('abSleepSel'); sl.value = '5'; sl.dispatchEvent(new Event('change', { bubbles: true })); })()");
  await sleep(120);
  const options = await ev("({ speed: ZivoAudiobooks.state().speed, sleep: ZivoAudiobooks.state().sleepMinutes })");
  check('speed and sleep timer controls update playback state', options.speed === 1.5 && options.sleep === 5, JSON.stringify(options));
  await ev("(() => { const sl = document.getElementById('abSleepSel'); sl.value = '0'; sl.dispatchEvent(new Event('change', { bubbles: true })); })()");
  await sleep(120);
  await ev("document.getElementById('abPlayBtn').click()");
  const pausedSaved = await c.waitFor("ZivoAudiobooks.state().playing === false && ZivoAudiobooks.state().audioTime > 0.1", 3000);
  await sleep(500);
  const saved = await ev(`fetch('/api/audiobooks/${seed.ready}').then(r => r.json()).then(d => ({ chapter_index: d.book.chapter_index, position_sec: d.book.position_sec, label: document.getElementById('abPlayBtn').getAttribute('aria-label') }))`);
  check('pausing saves the listening position to the server', pausedSaved && saved.label === 'Play' && saved.chapter_index === 0 && saved.position_sec > 0.1, JSON.stringify(saved));

  // Select the second chapter, confirm detail transcript and real download endpoints.
  await ev("document.querySelectorAll('#abChapters .ab-chapter-row')[1].click()");
  const second = await c.waitFor(`ZivoAudiobooks.state().audioChapter === 1 && ZivoAudiobooks.state().chapterDetailIdx === 1 && ZivoAudiobooks.state().chapterDetail && ZivoAudiobooks.state().chapterDetail.has_text && !!document.querySelector('#abChapterDetailHost .ab-transcript')`, 8000);
  const secondInfo = await ev("({ playing: ZivoAudiobooks.state().playing, prepared: ZivoAudiobooks.state().preparedIndex, transcript: (document.querySelector('#abChapterDetailHost .ab-transcript-body')||{}).textContent.slice(0, 80), segs: document.querySelectorAll('#abChapterDetailHost .ab-seg').length, title: (document.getElementById('abNowTitle')||{}).textContent, current: [...document.querySelectorAll('#abChapters .ab-chapter-row')].findIndex(r => r.classList.contains('is-current')) })");
  check('selecting chapter 2 plays it and loads its synced transcript detail',
    second && secondInfo.playing && secondInfo.prepared === 1 && secondInfo.current === 1 && secondInfo.segs >= 1 &&
    /Snow|second/i.test(secondInfo.title + ' ' + secondInfo.transcript), JSON.stringify(secondInfo));
  await ev("document.getElementById('abPlayBtn').click()");
  await sleep(250);
  const downloads = await ev(`(async () => {
    const zip = await fetch('/api/audiobooks/${seed.ready}/download?format=zip');
    const zbuf = new Uint8Array(await zip.arrayBuffer());
    const m4b = await fetch('/api/audiobooks/${seed.ready}/download?format=m4b');
    const mbuf = await m4b.arrayBuffer();
    const audio = await fetch('/api/audiobooks/${seed.ready}/chapters/0/audio', { headers: { Range: 'bytes=0-15' } });
    const abuf = new Uint8Array(await audio.arrayBuffer());
    return { zipStatus: zip.status, zipDisp: zip.headers.get('content-disposition') || '', zipMagic: zbuf[0] === 80 && zbuf[1] === 75 && zbuf.length > 200,
             m4bStatus: m4b.status, m4bType: m4b.headers.get('content-type') || '', m4bBytes: mbuf.byteLength, m4bDisp: m4b.headers.get('content-disposition') || '',
             audioStatus: audio.status, audioRange: audio.headers.get('content-range') || '', audioLen: abuf.length };
  })()`);
  check('downloads and ranged audio streaming work from the browser',
    downloads.zipStatus === 200 && /attachment/.test(downloads.zipDisp) && downloads.zipMagic &&
    downloads.m4bStatus === 200 && /audio\/mp4/.test(downloads.m4bType) && downloads.m4bBytes > 200 && /attachment/.test(downloads.m4bDisp) &&
    downloads.audioStatus === 206 && /^bytes 0-15\//.test(downloads.audioRange) && downloads.audioLen === 16, JSON.stringify(downloads));
  await c.shot('audiobooks_player_chapter_light');
  await ev("document.getElementById('abBackBtn').click()");
  await c.waitFor("ZivoAudiobooks.state().view === 'library' && !!document.querySelector('.ab-studio')", 4000);
  await sleep(200);

  // Study edition detail and interactive quick check.
  await ev(`(() => { const card = ${cardFor('The Water Cycle')}; card.querySelector('.ab-book-actions .pg-btn.is-primary').click(); })()`);
  const studyOpen = await c.waitFor(`ZivoAudiobooks.state().view === 'player' && ZivoAudiobooks.state().book && ZivoAudiobooks.state().book.id === ${seed.study} && !!document.querySelector('#abChapterDetailHost .ab-check-opt')`, 8000);
  const studyUi = await ev("({ badge: !!document.querySelector('.ab-badge.is-study'), intro: (document.querySelector('#abChapterDetailHost .ab-study-block p')||{}).textContent, terms: document.querySelectorAll('#abChapterDetailHost .ab-terms li').length, opts: [...document.querySelectorAll('#abChapterDetailHost .ab-check-opt')].map(b => b.textContent), hasRecap: [...document.querySelectorAll('#abChapterDetailHost .ab-study-block h4')].some(h => h.textContent === 'Recap') })");
  check('study edition chapter shows intro, key terms, recap and quick check', studyOpen && studyUi.badge && /short chapter/.test(studyUi.intro || '') && studyUi.terms === 1 && studyUi.opts.length === 4 && studyUi.hasRecap, JSON.stringify(studyUi));
  await ev("document.querySelectorAll('#abChapterDetailHost .ab-check-opt')[1].click()");
  await sleep(150);
  const wrongPick = await ev("({ wrong: document.querySelectorAll('#abChapterDetailHost .ab-check-opt.is-wrong').length, correct: document.querySelectorAll('#abChapterDetailHost .ab-check-opt.is-correct').length, why: (document.querySelector('#abChapterDetailHost .ab-check-why')||{}).textContent, picks: ZivoAudiobooks.state().checkPicks })");
  await ev("document.querySelector('#abChapterDetailHost .ab-skip-btn').click()");
  await sleep(150);
  const resetCheck = await ev("({ picks: Object.keys(ZivoAudiobooks.state().checkPicks).length, wrong: document.querySelectorAll('#abChapterDetailHost .ab-check-opt.is-wrong').length })");
  check('quick check marks the right and wrong options, explains why and can be reset', wrongPick.wrong === 1 && wrongPick.correct === 1 && /Heat gives water molecules/.test(wrongPick.why || '') && resetCheck.picks === 0 && resetCheck.wrong === 0, JSON.stringify({ wrongPick, resetCheck }));
  await c.shot('audiobooks_study_player_light');
  await ev("document.getElementById('abBackBtn').click()");
  await c.waitFor("ZivoAudiobooks.state().view === 'library' && !!document.querySelector('.ab-studio')", 4000);
  await sleep(200);

  // Two-step delete from the library card.
  await ev(`(() => { const card = ${cardFor('The Water Cycle')}; const btns = [...card.querySelectorAll('.ab-book-actions button')]; btns.find(b => b.textContent === 'Delete').click(); })()`);
  await sleep(150);
  const confirmUi = await ev(`(() => { const card = ${cardFor('The Water Cycle')}; return { buttons: [...card.querySelectorAll('.ab-book-actions button')].map(b => b.textContent) }; })()`);
  await ev(`(() => { const card = ${cardFor('The Water Cycle')}; const btns = [...card.querySelectorAll('.ab-book-actions button')]; btns.find(b => b.textContent === 'Cancel').click(); })()`);
  await sleep(150);
  const afterCancel = await ev(`(() => { const card = ${cardFor('The Water Cycle')}; return { buttons: [...card.querySelectorAll('.ab-book-actions button')].map(b => b.textContent) }; })()`);
  await ev(`(() => { const card = ${cardFor('The Water Cycle')}; [...card.querySelectorAll('.ab-book-actions button')].find(b => b.textContent === 'Delete').click(); })()`);
  await sleep(150);
  await ev(`(() => { const card = ${cardFor('The Water Cycle')}; [...card.querySelectorAll('.ab-book-actions button')].find(b => b.textContent === 'Confirm delete').click(); })()`);
  const deleted = await c.waitFor(`!${cardFor('The Water Cycle')} && ZivoAudiobooks.state().books.every(b => b.id !== ${seed.study})`, 5000);
  const gone = await ev(`fetch('/api/audiobooks/${seed.study}').then(r => r.status)`);
  check('Delete asks for confirmation, can be cancelled, then removes the audiobook and its files', confirmUi.buttons.includes('Confirm delete') && confirmUi.buttons.includes('Cancel') && afterCancel.buttons.includes('Delete') && !afterCancel.buttons.includes('Confirm delete') && deleted && gone === 404, JSON.stringify({ confirmUi, afterCancel, deleted, gone }));

  // Dark 390px mobile layout for library and player.
  await c.viewport(390, 844, true);
  await c.load('dark', '', { 'zivo-starter-dismissed-v1': '1' });
  await c.waitFor("!!window.ZivoAudiobooks && typeof state === 'string'", 8000);
  await ev("navigatePage('audiobooks')");
  const mobBoot = await c.waitFor("document.body.dataset.page === 'audiobooks' && window.ZivoAudiobooks && ZivoAudiobooks.state().loaded && !!document.querySelector('.ab-studio')", 10000);
  await sleep(250);
  const mobile = await ev(`(() => { const panel = document.querySelector('.ab-panel').getBoundingClientRect(); const card = document.querySelector('#abBookList .ab-book').getBoundingClientRect(); return {
    theme: document.documentElement.getAttribute('data-theme'),
    vw: innerWidth, scroll: document.documentElement.scrollWidth,
    panel: { l: Math.round(panel.left), r: Math.round(panel.right), w: Math.round(panel.width) },
    card: { l: Math.round(card.left), r: Math.round(card.right), w: Math.round(card.width) },
    stacked: panel.bottom <= card.top + 1, cards: document.querySelectorAll('#abBookList .ab-book').length,
    modes: document.querySelectorAll('.ab-mode').length
  }; })()`);
  check('390 px dark library stacks the create panel above single-column cards without overflow', mobBoot && mobile.theme === 'dark' && mobile.scroll <= mobile.vw + 1 && mobile.panel.r <= mobile.vw + 1 && mobile.card.r <= mobile.vw + 1 && mobile.stacked && mobile.modes === 2, JSON.stringify(mobile));
  await c.shot('audiobooks_library_dark_mobile');
  await ev(`(() => { const card = ${cardFor('How Weather Works')}; card.querySelector('.ab-book-actions .pg-btn.is-primary').click(); })()`);
  const mobPlayerReady = await c.waitFor(`ZivoAudiobooks.state().view === 'player' && ZivoAudiobooks.state().book && ZivoAudiobooks.state().book.id === ${seed.ready} && !!document.getElementById('abPlayBtn')`, 8000);
  const mobilePlayer = await ev(`(() => { const play = document.getElementById('abPlayBtn').getBoundingClientRect(); const seek = document.getElementById('abSeek').getBoundingClientRect(); return { scroll: document.documentElement.scrollWidth, vw: innerWidth, play: Math.round(play.width), seekW: Math.round(seek.width), seekR: Math.round(seek.right), dl: document.querySelectorAll('#abDownloadsCard .ab-download-link').length, hero: (() => { const h = document.querySelector('.ab-player-hero'); return getComputedStyle(h).flexDirection; })() }; })()`);
  check('390 px dark player fits the transport, chapters and downloads without overflow', mobPlayerReady && mobilePlayer.scroll <= mobilePlayer.vw + 1 && mobilePlayer.play >= 44 && mobilePlayer.seekW > 80 && mobilePlayer.seekR <= mobilePlayer.vw && mobilePlayer.dl === 2 && mobilePlayer.hero === 'column', JSON.stringify(mobilePlayer));
  await c.shot('audiobooks_player_dark_mobile');

  const errors = await ev("({ errors: [], consoleErrors: [] })").catch(() => ({ errors: [], consoleErrors: [] }));
  const cleanErrors = c.errors.length === 0 && c.consoleErrors.length === 0;
  const badNet = c.netFail.filter(x => !/\/api\/audiobooks\/\d+$/.test(x));
  check('no console errors or failed requests during the audiobook flows', cleanErrors && badNet.length === 0, JSON.stringify({ errors: c.errors, consoleErrors: c.consoleErrors, netFail: badNet.slice(0, 6) }));
  // Leave the shared Chrome target clean so later QA scripts start from a fresh page.
  try { await send('Page.navigate', { url: 'about:blank' }); await sleep(250); } catch (e) {}
  console.log('\\n' + pass + ' passed, ' + fail + ' failed');
  c.close();
  process.exit(fail ? 1 : 0);
}

main().catch(e => { console.error(e); process.exit(1); });
