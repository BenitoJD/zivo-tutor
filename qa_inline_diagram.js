#!/usr/bin/env node
/* Browser QA for the inline Diagram action on the simple study surface.
 * Tapping Diagram in "Make it stick" must draw the explanation as a diagram
 * inside that chat message (pending sketch -> sanitized SVG), never navigate
 * to the Diagrams tool page, reuse an existing hidden diagram when present,
 * avoid duplicate jobs, and recover from failures with Try again. */
process.env.ZIVO_URL = process.env.ZIVO_URL || 'http://127.0.0.1:8788';
process.env.CDP_URL = process.env.CDP_URL || 'http://127.0.0.1:9334';
const fs = require('fs');
const { connect, sleep } = require('./qa_lib.js');
const OUT = '/tmp/zivo_inline_diagram_qa';
fs.mkdirSync(OUT, { recursive: true });
let passed = 0, failed = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok || !detail ? '' : '  ' + String(detail).slice(0, 1400)));
  if (ok) passed++; else { failed++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 600) : '')); }
}

const REPLY = 'Ice floats because water expands when it freezes. In most liquids, cooling lets molecules pack closer together and become denser. Water is different: its molecules form an open crystal lattice held by hydrogen bonds, so the same mass takes up more volume and ice becomes about 9 percent less dense than liquid water. A useful picture is a crowded room where everyone holds hands in a rigid grid. They end up taking more space than when they stand loosely. That open structure also explains why ice insulates the water below it, helping fish survive under a frozen lake.';
const DIAG_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 220" width="480" height="220"><title>Ice lattice diagram</title><script>window.__zsDiagPwned = true;</script><rect x="12" y="12" width="456" height="196" rx="18" fill="#f4f8ff" stroke="#cfe0fb"/><text x="30" y="54" font-family="Arial" font-size="20" fill="#16233b" onclick="window.__zsDiagPwned = true">Open ice lattice</text><circle cx="120" cy="130" r="18" fill="#2c65e9"/><circle cx="240" cy="130" r="18" fill="#2c65e9"/><circle cx="360" cy="130" r="18" fill="#2c65e9"/><path d="M120 130 L240 130 L360 130" stroke="#2c65e9" stroke-width="4" fill="none"/></svg>';

function payload(question, reply) {
  return {
    ok: true, session_id: 'qa-diagram-local', assistant_message_id: null, user_message_id: null,
    session_title: question, reply, quiz: null, diagram: null, diagram_job: null,
    audio_b64: null, reasoning_effort: 'high', reasoning_why: 'balanced explanation depth', reasoning_mode: 'auto',
    sources: [], blocks: [], review_items: [], tools_used: [], compactions: [], memory: null,
    speech_timing: null, speech_segments: null, speech_part: null, speech_more: false,
    answer_cache: { hit: false, stored: false }, tts_error: null, voice_speed: 1.0
  };
}

async function sendFakeTurn(c, question, reply) {
  await c.ev(`(() => {
    window.__zsFakeReply = ${JSON.stringify(reply)};
    window.__zsFakeQuestion = ${JSON.stringify(question)};
    const input = document.getElementById('input');
    input.value = window.__zsFakeQuestion;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    document.getElementById('sendBtn').click();
    return true;
  })()`);
  return c.waitFor("document.querySelectorAll('#thread .msg.ai').length >= 1 && !!document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]')", 8000);
}

(async () => {
  const c = await connect({ out: OUT, w: 1440, h: 900 });
  try {
    await c.send('Network.setBypassServiceWorker', { bypass: true }).catch(() => {});
    await c.send('Network.setCacheDisabled', { cacheDisabled: true }).catch(() => {});
    await c.viewport(1440, 900, false, 1);
    await c.load('light', '', { 'zivo-starter-dismissed-v1': '1', 'zivo-speak-replies': '0' });
    const ready = await c.waitFor('typeof window.ZivoStudyChat === "object" && document.body.dataset.zsBuilt === "1" && typeof window.ZivoRich === "object" && typeof window.ZivoEta === "object"', 12000);
    await sleep(600);
    check('shell is ready for inline diagram QA', ready);

    await c.ev(`(() => {
      try { readinessState.data = { ready: true, subsystems: { pi_tutor: { ok: true } } }; } catch (e) {}
      window.ZivoEta.chatAsync = function () {
        return Promise.resolve({ ok: true, status: 200, j: ${JSON.stringify(payload('Why does ice float?', REPLY))} });
      };
      window.__zsDiagramMode = 'ready';
      window.__zsDiagramPosts = [];
      window.__zsDiagramGets = 0;
      window.__zsDiagramReadySeen = {};
      window.__zsDiagramSvg = ${JSON.stringify(DIAG_SVG)};
      window.__zsDiagPwned = false;
      window.__zsOrigFetch = window.fetch;
      function jsonResponse(status, body) {
        return new Response(JSON.stringify(body), { status: status, headers: { 'Content-Type': 'application/json' } });
      }
      window.fetch = function (url, opts) {
        var u = String(url || '');
        if (u.indexOf('/api/diagram_job') === 0) {
          opts = opts || {};
          var method = String(opts.method || 'GET').toUpperCase();
          if (method === 'POST') {
            var body = {};
            try { body = JSON.parse(String(opts.body || '{}')); } catch (e) {}
            window.__zsDiagramPosts.push(body);
            var postId = 'qa-job-' + window.__zsDiagramPosts.length;
            return Promise.resolve(jsonResponse(200, { ok: true, id: postId, job_id: postId, status: 'pending' }));
          }
          var m = /[?&]id=([^&]+)/.exec(u);
          var jid = m ? decodeURIComponent(m[1]) : '';
          window.__zsDiagramGets += 1;
          var mode = window.__zsDiagramMode;
          if (mode === 'pending') return Promise.resolve(jsonResponse(200, { ok: true, id: jid, status: 'pending' }));
          if (mode === 'fail') return Promise.resolve(jsonResponse(200, { ok: true, id: jid, status: 'failed', diagram: null, error: 'Illustrator unavailable right now' }));
          if (mode === '404') return Promise.resolve(jsonResponse(404, { ok: false, error: 'diagram job not found or expired' }));
          window.__zsDiagramReadySeen[jid] = (window.__zsDiagramReadySeen[jid] || 0) + 1;
          if (window.__zsDiagramReadySeen[jid] === 1) return Promise.resolve(jsonResponse(200, { ok: true, id: jid, status: 'pending' }));
          return Promise.resolve(jsonResponse(200, { ok: true, id: jid, status: 'ready', diagram: window.__zsDiagramSvg }));
        }
        return window.__zsOrigFetch.apply(this, arguments);
      };
      // Keep replies dynamic with the fake turn question/reply.
      window.ZivoEta.chatAsync = function (reqBody) {
        var q = String((reqBody && reqBody.text) || window.__zsFakeQuestion || '');
        var r = window.__zsFakeReply || ${JSON.stringify(REPLY)};
        var j = ${JSON.stringify(payload('Why does ice float?', REPLY))};
        j.reply = r; j.session_title = q;
        return Promise.resolve({ ok: true, status: 200, j: j });
      };
      return true;
    })()`);

    const row1 = await sendFakeTurn(c, 'Why does ice float?', REPLY);
    check('a normal tutor reply has the Make it stick Diagram action', row1);

    // ── 1. Clicking Diagram draws the diagram inline inside the chat row ──
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]').click(); true");
    const pending1 = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-pending')", 1500);
    const mid = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const wrap = row ? row.querySelector('.zs-diagram-wrap') : null;
      const actions = document.getElementById('zsToolOverlay');
      return {
        page: document.body.dataset.page, wrap: !!wrap, pending: !!(wrap && wrap.querySelector('.zs-diagram-pending')),
        pendingText: wrap ? String(wrap.textContent || '') : '',
        overlay: !!(actions && !actions.hidden), posts: window.__zsDiagramPosts.slice(),
        rowHasRightRail: !!row.querySelector('.zs-bottom .zs-action'),
      };
    })()`);
    check('clicking Diagram shows a pending sketch inside the chat without leaving the tutor page',
      pending1 && mid.wrap && mid.pending && /Drawing a diagram/i.test(mid.pendingText) && mid.page === 'tutor' && !mid.overlay && mid.rowHasRightRail,
      JSON.stringify(mid));

    const ready1 = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card svg')", 7000);
    await sleep(300);
    const done = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const wrap = row ? row.querySelector('.zs-diagram-wrap') : null;
      const card = wrap ? wrap.querySelector('.zs-diagram-card') : null;
      const svg = card ? card.querySelector('svg') : null;
      const rect = card ? card.getBoundingClientRect() : null;
      const tx = row ? row.querySelector('.ai-text') : null;
      const txRect = tx ? tx.getBoundingClientRect() : null;
      const bottom = row ? row.querySelector('.zs-bottom') : null;
      const pbRect = bottom ? bottom.getBoundingClientRect() : null;
      const btn = row ? row.querySelector('[data-zs-action="diagram"]') : null;
      return {
        page: document.body.dataset.page, posts: window.__zsDiagramPosts.slice(), gets: window.__zsDiagramGets,
        hasCard: !!card, hasSvg: !!svg, svgLabel: svg ? (svg.getAttribute('aria-label') || '') : '',
        scripts: svg ? svg.querySelectorAll('script').length : -1, pwned: !!window.__zsDiagPwned,
        onAttrs: svg ? [...svg.querySelectorAll('*')].some(function(n){ return [...n.attributes].some(function(a){ return /^on/i.test(a.name); }); }) : true,
        display: card ? getComputedStyle(card).display : '', cardTop: rect ? Math.round(rect.top) : 0, cardH: rect ? Math.round(rect.height) : 0, cardW: rect ? Math.round(rect.width) : 0,
        afterText: !!(rect && txRect && rect.top >= txRect.bottom - 2), beforeRail: !!(rect && pbRect && rect.bottom <= pbRect.top + 8),
        btnDone: !!(btn && btn.classList.contains('is-done')), wrapCount: row.querySelectorAll('.zs-diagram-wrap').length,
        overlayOpen: !!document.getElementById('zsToolOverlay') && !document.getElementById('zsToolOverlay').hidden,
        pageDiagramsHidden: !!document.getElementById('pageDiagrams') && document.getElementById('pageDiagrams').hidden,
      };
    })()`);
    check('diagram renders inside the chat row below the answer and above the rail',
      ready1 && done.hasCard && done.hasSvg && done.display !== 'none' && done.cardH > 60 && done.cardW > 200 && done.afterText && done.beforeRail && done.wrapCount === 1 && done.page === 'tutor' && done.pageDiagramsHidden,
      JSON.stringify(done));
    check('diagram job is started once with the answer question and reply text',
      done.posts.length === 1 && done.posts[0].question === 'Why does ice float?' && done.posts[0].explanation === REPLY && done.posts[0].session_id === 'qa-diagram-local',
      JSON.stringify(done.posts));
    check('returned SVG is sanitized (no scripts or inline handlers) and labeled',
      done.svgLabel === 'Ice lattice diagram' && done.scripts === 0 && !done.pwned && !done.onAttrs, JSON.stringify(done));
    await c.shot('01-inline-diagram-light');

    // Clicking Diagram again must not start another job or duplicate the diagram.
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]').click(); true");
    await sleep(400);
    const again = await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      return { posts: window.__zsDiagramPosts.length, wraps: row.querySelectorAll('.zs-diagram-wrap').length, cards: row.querySelectorAll('.zs-diagram-card').length, page: document.body.dataset.page };
    })()`);
    check('clicking Diagram again keeps the same inline diagram without a duplicate job',
      again.posts === 1 && again.wraps === 1 && again.cards === 1 && again.page === 'tutor', JSON.stringify(again));

    // ── 2. Failure + Try again recovers inline ────────────────────────
    await c.ev("window.newChat(); window.__zsDiagramMode = 'fail'; true");
    await c.waitFor("document.getElementById('welcome').hidden === false", 3000);
    await sendFakeTurn(c, 'Explain the water cycle.', REPLY);
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]').click(); true");
    const failedShown = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-error')", 5000);
    const errState = await c.ev(`(() => {
      const err = document.querySelector('#thread .msg.ai .zs-diagram-error');
      const btn = document.querySelector('#thread .msg.ai .zs-diagram-retry');
      return { text: err ? String(err.textContent || '') : '', retry: !!btn, page: document.body.dataset.page, posts: window.__zsDiagramPosts.length };
    })()`);
    check('a failed diagram shows an inline error and Try again inside the chat',
      failedShown && /Illustrator unavailable right now/.test(errState.text) && errState.retry && errState.page === 'tutor' && errState.posts === 2,
      JSON.stringify(errState));

    await c.ev("window.__zsDiagramMode = 'ready'; document.querySelector('#thread .msg.ai .zs-diagram-retry').click(); true");
    const retried = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card svg') && !document.querySelector('#thread .msg.ai .zs-diagram-error')", 7000);
    const retryState = await c.ev("({ posts: window.__zsDiagramPosts.length, cards: document.querySelectorAll('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card').length, err: !!document.querySelector('#thread .msg.ai .zs-diagram-error'), done: !!document.querySelector('#thread .msg.ai [data-zs-action=\"diagram\"].is-done') })");
    check('Try again starts a new job and draws the diagram inline',
      retried && retryState.posts === 3 && retryState.cards === 1 && !retryState.err && retryState.done, JSON.stringify(retryState));

    // ── 3. Existing hidden diagram from the chat shell is reused inline ──
    await c.ev("window.newChat(); true");
    await c.waitFor("document.getElementById('welcome').hidden === false", 3000);
    const beforeLegacy = await c.ev("window.__zsDiagramPosts.length");
    await sendFakeTurn(c, 'Why is the sky blue?', REPLY);
    await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const body = row.querySelector('.ai-body');
      const slot = document.createElement('div'); slot.className = 'diagram-slot';
      const fig = document.createElement('figure'); fig.className = 'diagram-card';
      const holder = document.createElement('div');
      holder.innerHTML = window.__zsDiagramSvg;
      fig.appendChild(holder.querySelector('svg'));
      slot.appendChild(fig);
      body.appendChild(slot);
      return true;
    })()`);
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]').click(); true");
    const legacyDone = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card svg')", 1500);
    const legacyState = await c.ev("({ posts: window.__zsDiagramPosts.length, slot: !!document.querySelector('#thread .msg.ai .diagram-slot'), wrap: document.querySelectorAll('#thread .msg.ai .zs-diagram-wrap').length, visible: (() => { const c = document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card'); return !!c && getComputedStyle(c).display !== 'none' && c.getBoundingClientRect().height > 40; })() })");
    check('an existing hidden diagram for the row is shown inline without starting another job',
      legacyDone && legacyState.posts === beforeLegacy && !legacyState.slot && legacyState.wrap === 1 && legacyState.visible, JSON.stringify(legacyState));

    // ── 4. A hidden diagram job still in progress is awaited, not duplicated ──
    await c.ev("window.newChat(); true");
    await c.waitFor("document.getElementById('welcome').hidden === false", 3000);
    const beforePendingLegacy = await c.ev("window.__zsDiagramPosts.length");
    await sendFakeTurn(c, 'How do volcanoes work?', REPLY);
    await c.ev(`(() => {
      const row = document.querySelector('#thread .msg.ai');
      const body = row.querySelector('.ai-body');
      const slot = document.createElement('div'); slot.className = 'diagram-slot';
      const fig = document.createElement('figure'); fig.className = 'diagram-card diagram-pending';
      fig.textContent = 'Illustrator is sketching this diagram…';
      slot.appendChild(fig);
      body.appendChild(slot);
      window.__zsLegacySlot = slot;
      return true;
    })()`);
    await c.ev("document.querySelector('#thread .msg.ai .zs-bottom [data-zs-action=\"diagram\"]').click(); true");
    const waitShown = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-pending')", 1500);
    const pendingLegacyState = await c.ev("({ posts: window.__zsDiagramPosts.length })");
    await c.ev(`(() => {
      const slot = window.__zsLegacySlot;
      const fig = document.createElement('figure'); fig.className = 'diagram-card';
      const holder = document.createElement('div'); holder.innerHTML = window.__zsDiagramSvg;
      fig.appendChild(holder.querySelector('svg'));
      slot.replaceChildren(fig);
      return true;
    })()`);
    const upgraded = await c.waitFor("!!document.querySelector('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card svg') && !document.querySelector('#thread .msg.ai .diagram-slot')", 2500);
    const upgradedState = await c.ev("({ posts: window.__zsDiagramPosts.length, cards: document.querySelectorAll('#thread .msg.ai .zs-diagram-wrap .zs-diagram-card').length })");
    check('a hidden in-progress diagram is awaited and adopted without starting a duplicate job',
      waitShown && pendingLegacyState.posts === beforePendingLegacy && upgraded && upgradedState.posts === beforePendingLegacy && upgradedState.cards === 1,
      JSON.stringify({ waitShown, pendingLegacyState, upgradedState }));

    check('no runtime exceptions across inline diagram QA', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    try { await c.ev("try{localStorage.removeItem('zivo-speak-replies')}catch(e){}; true"); } catch (e) {}
    c.close();
  }
  console.log(`INLINE DIAGRAM QA SUMMARY: ${passed}/${passed + failed} passed; screenshots=${OUT}`);
  if (failed) { console.log('Failures:'); failures.forEach(f => console.log(' - ' + f)); process.exit(1); }
})();
