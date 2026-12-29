#!/usr/bin/env node
/* Diagrams studio QA: Archify interactive canvas in a sandboxed iframe, 10 types, 9 presets,
 * 3 sources, generation/refine payloads, downloads, framing/security headers, saved library,
 * tutor handoff, cartoon explainer path, theme sync, mobile dark fit and desktop dark fit. */
const fs = require('fs');
const path = require('path');
const cp = require('child_process');
const { connect, sleep, CDP } = require('./qa_lib.js');

const ROOT = __dirname;
let pass = 0, fail = 0;
function check(name, ok, detail) { console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (detail ? '  ' + detail : '')); ok ? pass++ : fail++; }
function seedDb(script) {
  return cp.execFileSync(path.join(ROOT, '.venv/bin/python'), ['-c', script], {
    cwd: ROOT,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: 'postgresql:///zivo_tutor_test' }),
    encoding: 'utf8'
  }).trim();
}
const CLEAN_SQL = "import history_db\nhistory_db.init_db()\nwith history_db._connect() as c:\n    c.execute('TRUNCATE TABLE diagrams, notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')\n    c.execute('DELETE FROM answer_cache')\n";
const CARTOON_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Smiling water drop rises to a cloud and falls as rain" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif">'
  + '<title>Water drop and cloud</title>'
  + '<desc>Warm water rises, cools into a cloud, and falls as rain.</desc>'
  + '<rect x="0" y="0" width="480" height="300" rx="26" fill="#dff4ff"/>'
  + '<circle cx="72" cy="72" r="24" fill="#ffe08a" stroke="#1f2937" stroke-width="3"/>'
  + '<circle cx="65" cy="68" r="2.4" fill="#1f2937"/><circle cx="79" cy="68" r="2.4" fill="#1f2937"/>'
  + '<path d="M64 78 Q72 85 80 78" fill="none" stroke="#1f2937" stroke-width="2.6" stroke-linecap="round"/>'
  + '<text x="112" y="46" font-size="27" font-weight="700" fill="#1f2937">Water travels up</text>'
  + '<path d="M96 128 C96 128 74 164 74 184 C74 200 87 212 102 212 C117 212 130 200 130 184 C130 164 108 128 96 128 Z" fill="#6fa8ff" stroke="#1f2937" stroke-width="3" stroke-linejoin="round"/>'
  + '<circle cx="90" cy="180" r="3" fill="#1f2937"/><circle cx="108" cy="180" r="3" fill="#1f2937"/>'
  + '<path d="M92 191 Q101 198 109 191" fill="none" stroke="#1f2937" stroke-width="2.6" stroke-linecap="round"/>'
  + '<rect x="248" y="104" width="158" height="74" rx="37" fill="#ffffff" stroke="#8ecdf0" stroke-width="3"/>'
  + '<circle cx="286" cy="132" r="2.6" fill="#1f2937"/><circle cx="302" cy="132" r="2.6" fill="#1f2937"/>'
  + '<path d="M288 143 Q294 148 301 143" fill="none" stroke="#1f2937" stroke-width="2.4" stroke-linecap="round"/>'
  + '<text x="327" y="147" font-size="22" font-weight="700" text-anchor="middle" fill="#1f2937">Cloud</text>'
  + '<path d="M164 142 L236 142" fill="none" stroke="#1f2937" stroke-width="3" stroke-linecap="round" marker-end="url(#arrow)"/>'
  + '<text x="322" y="232" font-size="21" font-weight="700" fill="#1f2937">Rain falls</text>'
  + '<text x="70" y="264" font-size="21" font-weight="700" fill="#1f2937">Water rises</text>'
  + '<defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 L10 5 L0 10 Z" fill="#1f2937"/></marker></defs>'
  + '</svg>';
const ADD_CARTOON_SQL = `import history_db, diagrams_studio, tenant, json
tenant.activate('public', None)
history_db.init_db()
svg = ${JSON.stringify(CARTOON_SVG)}
spec = diagrams_studio.cartoon_spec('Water drop and cloud', svg, prompt='Show the water cycle for a young learner.')
d = history_db.save_diagram(title=spec['meta']['title'], diagram_type='workflow', preset='cartoon', prompt='Show the water cycle for a young learner.', source_kind='prompt', source_label='Water cycle cartoon prompt', source_ref='', spec=spec)
print(json.dumps(d))
`;

const SEED_SQL = `import history_db, diagrams_studio, json, tenant
tenant.activate('public', None)
history_db.init_db()
with history_db._connect() as c:
    c.execute('TRUNCATE TABLE diagrams, notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')
    c.execute('DELETE FROM answer_cache')
workflow_spec = {
  'schema_version': 2, 'diagram_type': 'workflow',
  'meta': {'title': 'Water cycle workflow'},
  'layout': {'mode': 'auto'},
  'lanes': [{'id': 'sky', 'label': 'Sky'}, {'id': 'ground', 'label': 'Ground'}],
  'mainPath': ['evaporate', 'condense', 'rain'],
  'nodes': [
    {'id': 'evaporate', 'lane': 'ground', 'type': 'external', 'label': 'Evaporation', 'sublabel': 'Sun heats water'},
    {'id': 'condense', 'lane': 'sky', 'type': 'cloud', 'label': 'Condensation', 'sublabel': 'Clouds form'},
    {'id': 'rain', 'lane': 'ground', 'type': 'cloud', 'label': 'Precipitation', 'sublabel': 'Rain and snow'},
  ],
  'edges': [
    {'from': 'evaporate', 'to': 'condense', 'label': 'vapor rises', 'variant': 'emphasis'},
    {'from': 'condense', 'to': 'rain', 'label': 'droplets fall', 'variant': 'emphasis'},
  ],
  'cards': [{'dot': 'cyan', 'title': 'Driven by the Sun', 'items': ['The Sun powers the water cycle.', 'Water changes state as it moves.']}],
}
w = diagrams_studio.normalize_spec(workflow_spec, diagram_type='workflow', preset='blueprint')
second = history_db.save_diagram(title=w['meta']['title'], diagram_type='workflow', preset='blueprint', prompt='Explain the water cycle as a workflow', source_kind='prompt', source_label='Water cycle prompt', source_ref='', spec=w)
arch_spec = {
  'schema_version': 1, 'diagram_type': 'architecture',
  'meta': {'title': 'HTTPS login flow'},
  'layout': {'mode': 'auto'},
  'components': [
    {'id': 'browser', 'type': 'frontend', 'label': 'Browser', 'sublabel': 'Client app'},
    {'id': 'api', 'type': 'backend', 'label': 'Orders API', 'sublabel': 'Login endpoint'},
    {'id': 'auth', 'type': 'security', 'label': 'Auth service', 'sublabel': 'Verifies token'},
    {'id': 'db', 'type': 'database', 'label': 'User database', 'sublabel': 'Accounts'},
  ],
  'connections': [
    {'from': 'browser', 'to': 'api', 'label': 'Submit login', 'variant': 'emphasis'},
    {'from': 'api', 'to': 'auth', 'label': 'Verify token', 'variant': 'security'},
    {'from': 'auth', 'to': 'api', 'label': 'Claims', 'variant': 'default'},
    {'from': 'api', 'to': 'db', 'label': 'Load profile'},
    {'from': 'api', 'to': 'browser', 'label': 'Session', 'variant': 'default'},
  ],
  'cards': [{'dot': 'cyan', 'title': 'Secure login', 'items': ['The browser sends credentials over TLS.', 'The auth service verifies the token before profile data returns.']}],
}
a = diagrams_studio.normalize_spec(arch_spec, diagram_type='architecture', preset='signal-flow')
first = history_db.save_diagram(title=a['meta']['title'], diagram_type='architecture', preset='signal-flow', prompt='How HTTPS keeps a login secure', source_kind='prompt', source_label='HTTPS login prompt', source_ref='', spec=a)
note = history_db.save_note(title='Photosynthesis starter', subtitle='How plants make food', source_kind='text', source_label='Pasted notes', content={'title':'Photosynthesis starter','subtitle':'How plants make food','sections':[{'heading':'Light capture','points':['Chlorophyll absorbs light energy.','Water is split into oxygen and hydrogen.']},{'heading':'Sugar building','points':['Carbon dioxide is fixed into glucose.']}]})
doc = history_db.save_document('cell-notes.txt','txt','Plant cells contain a nucleus, chloroplasts and mitochondria that release energy for the cell.',sha256='d'*64,bytes_len=100,mime='text/plain',meta={'format':'txt'},source='upload')
print(json.dumps({'arch_id': first['id'], 'workflow_id': second['id'], 'note_id': note['id'], 'doc_id': doc['document']['id']}))
`;

async function main() {
  const seed = JSON.parse(seedDb(SEED_SQL));
  const c = await connect({ w: 1440, h: 900, out: '/tmp/zivo_diagrams_qa' });
  const { ev } = c;
  try { await c.send('Network.setCacheDisabled', { cacheDisabled: true }); } catch (e) {}
  async function fEval(expr, tries = 35) {
    const code = "(() => { const f = document.getElementById('dgFrame'); if (!f || !f.contentWindow) return { __wait: true }; try { return { v: f.contentWindow.eval(" + JSON.stringify(expr) + ") }; } catch (e) { return { __err: String(e && e.message || e) }; } })()";
    let last = '';
    for (let i = 0; i < tries; i++) {
      try {
        const res = await ev(code);
        if (res && res.__err) last = String(res.__err);
        else if (res && !res.__wait) return res.v;
      } catch (e) { last = String(e && e.message || e); }
      await sleep(180);
    }
    throw new Error('iframe eval failed: ' + last);
  }
  async function dismissStarter() {
    try {
      await ev("(() => { const m = document.getElementById('starterModal'); if (m) { const s = document.getElementById('starterSkipBtn'); if (s) s.click(); else m.remove(); } return true; })()");
      await sleep(150);
    } catch (e) {}
  }
  async function shotClean(name) {
    await dismissStarter();
    try {
      await ev("(() => { let s = document.getElementById('qaShotStyle'); if (!s) { s = document.createElement('style'); s.id = 'qaShotStyle'; s.textContent = '#toast{display:none!important;opacity:0!important;visibility:hidden!important}'; document.head.appendChild(s); } return true; })()");
      await c.shot(name);
      await ev("(() => { const s = document.getElementById('qaShotStyle'); if (s) s.remove(); return true; })()");
    } catch (e) { await c.shot(name).catch(function () {}); }
  }
  await c.load('light');
  await ev("navigatePage('diagrams')");
  const booted = await c.waitFor("document.body.dataset.page === 'diagrams' && window.ZivoDiagrams && ZivoDiagrams.state().loaded && ZivoDiagrams.state().frameLoaded && !!document.querySelector('.dg-frame')", 12000);
  await sleep(350);
  await dismissStarter();

  const shell = await ev("(() => { const st = ZivoDiagrams.state(); const frame = document.getElementById('dgFrame'); return { navActive: document.querySelector('.side-nav-item[data-page-link=diagrams]').classList.contains('is-active'), tabs: document.querySelectorAll('.dg-tab').length, types: document.querySelectorAll('.dg-type-btn').length, presets: document.querySelectorAll('.dg-preset-opt').length, saved: document.querySelectorAll('.dg-card').length, currentId: st.current && st.current.id, currentTitle: st.current && st.current.title, options: st.options, iframeSrc: st.frameSrc, frameLoaded: st.frameLoaded, toolbar: ['dgOpenFullBtn','dgDownloadHtmlBtn','dgDownloadJsonBtn','dgExplainBtn','dgQuizBtn'].every(id => !!document.getElementById(id)), gen: !!document.getElementById('dgGenerateBtn'), refine: !!document.getElementById('dgRefineBtn'), cmd: getCmdkItems().some(i => i.id === 'page-diagrams' && i.keys.join('') === 'GG'), mobileStrip: !!document.querySelector('.mobile-page-strip button[data-page-link=diagrams]'), docW: document.documentElement.scrollWidth, vw: innerWidth }; })()");
  check('Diagrams studio page opens and auto-loads the newest saved diagram',
    booted && shell.navActive && shell.tabs === 3 && shell.types === 10 && shell.presets === 9 && shell.saved === 2 && shell.currentId === seed.arch_id && shell.currentTitle === 'HTTPS login flow' && shell.options.type === 'architecture' && shell.options.preset === 'signal-flow' && shell.iframeSrc === ('/api/diagrams/' + seed.arch_id + '/view?theme=light') && shell.frameLoaded && shell.toolbar && shell.gen && shell.refine && shell.cmd && shell.mobileStrip && shell.docW <= shell.vw + 1,
    JSON.stringify(shell));
  await shotClean('diagrams_desktop_light');
  await ev("window.scrollTo(0, document.body.scrollHeight); true"); await sleep(200); await shotClean('diagrams_library_light'); await ev("window.scrollTo(0, 0); true"); await sleep(120);

  // Sandboxed Archify viewer: interaction, focus, reach, path, theme and preset controls.
  const sandbox = await ev("(() => { const f = document.getElementById('dgFrame'); return { attr: f.getAttribute('sandbox') || '', src: f.getAttribute('src') || '', title: f.title }; })()");
  const frameInfo = await fEval("(() => ({ title: document.title, theme: document.documentElement.dataset.theme, preset: document.documentElement.dataset.preset, hasSvg: !!document.querySelector('svg'), nodes: document.querySelectorAll('g[data-node-id]').length, hasExport: !!document.getElementById('btn-export'), hasRoute: !!document.getElementById('btn-route-probe'), hasFinder: !!document.getElementById('btn-node-finder'), hasOverview: !!document.getElementById('btn-overview-map'), hasPresent: !!document.getElementById('btn-present') }))()");
  let focus = null;
  const focusExpr = "(() => { const g = document.querySelector('g[data-node-id=\"api\"]'); if (!g) return { error: 'no api node' }; const chip0 = document.getElementById('focus-chip'); if (!chip0 || chip0.hidden) g.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window })); const chip = document.getElementById('focus-chip'); if (!chip || chip.hidden) return { chipHidden: true }; const up = document.getElementById('btn-reach-upstream'); const down = document.getElementById('btn-reach-downstream'); if (up && up.getAttribute('aria-pressed') !== 'true') up.click(); return { chipText: (chip.innerText || '').replace(/\\s+/g, ' ').trim(), chipHidden: chip.hidden, upstreamPressed: up && up.getAttribute('aria-pressed'), upstreamText: (up && up.innerText || '').replace(/\\s+/g, ' ').trim(), downstreamText: (down && down.innerText || '').replace(/\\s+/g, ' ').trim() }; })()";
  for (let i = 0; i < 25; i++) {
    try { focus = await fEval(focusExpr, 1); } catch (e) { focus = { error: String(e && e.message || e) }; }
    if (focus && !focus.error && focus.chipHidden === false && /Orders API/.test(focus.chipText || '') && focus.upstreamPressed === 'true') break;
    await sleep(200);
  }
  let routeInfo = null;
  for (let i = 0; i < 10; i++) {
    routeInfo = await fEval("(() => { const probe = document.getElementById('btn-route-probe'); if (!probe) return { error: 'no route button' }; if (probe.getAttribute('aria-pressed') !== 'true') probe.click(); return { routePressed: probe.getAttribute('aria-pressed'), routeVisible: document.getElementById('route-probe') && !document.getElementById('route-probe').hidden }; })()", 1);
    if (routeInfo && routeInfo.routePressed === 'true' && routeInfo.routeVisible) break;
    await sleep(150);
  }
  const viewerControls = await fEval("(() => { const themeBtn = document.getElementById('btn-theme'); if (themeBtn) themeBtn.click(); const afterTheme = document.documentElement.dataset.theme; const presetBtn = document.getElementById('btn-preset'); if (presetBtn) presetBtn.click(); const opt = document.querySelector('.preset-option[data-preset-value=\"blueprint\"]'); if (opt) opt.click(); return { afterTheme, preset: document.documentElement.dataset.preset, presetLabel: (document.getElementById('preset-label') || {}).textContent || '' }; })()");
  check('Archify viewer runs inside a sandboxed same-origin iframe with interactive Focus, Reach, Path, theme and preset controls',
    sandbox.attr.includes('allow-scripts') && sandbox.attr.includes('allow-same-origin') && sandbox.attr.includes('allow-downloads') && /^\/api\/diagrams\/\d+\/view\?theme=light$/.test(sandbox.src) &&
    frameInfo.theme === 'light' && frameInfo.preset === 'signal-flow' && frameInfo.hasSvg && frameInfo.nodes >= 4 && frameInfo.hasExport && frameInfo.hasRoute && frameInfo.hasFinder && frameInfo.hasOverview && frameInfo.hasPresent &&
    !focus.error && focus.chipHidden === false && /Orders API/.test(focus.chipText) && /Upstream/.test(focus.upstreamText) && /Downstream/.test(focus.downstreamText) && focus.upstreamPressed === 'true' && routeInfo && routeInfo.routePressed === 'true' && routeInfo.routeVisible &&
    viewerControls.afterTheme === 'dark' && viewerControls.preset === 'blueprint' && /Blueprint/i.test(viewerControls.presetLabel),
    JSON.stringify({ sandbox, frameInfo, focus, routeInfo, viewerControls }));

  // Outer theme switch refreshes iframe URL and viewer theme.
  await ev("setThemeChoice('dark')");
  const themeSwitched = await c.waitFor("document.documentElement.dataset.theme === 'dark' && ZivoDiagrams.state().frameSrc === '/api/diagrams/" + seed.arch_id + "/view?theme=dark' && ZivoDiagrams.state().frameLoaded", 8000);
  const darkFrame = await fEval("(() => ({ theme: document.documentElement.dataset.theme, themeLabel: (document.getElementById('theme-label') || {}).textContent || '' }))()");
  check('outer Dark theme switches the iframe to ?theme=dark and the viewer follows', themeSwitched && darkFrame.theme === 'dark', JSON.stringify({ themeSwitched, darkFrame }));
  await c.shot('diagrams_desktop_dark');
  await ev("setThemeChoice('light')");
  await c.waitFor("document.documentElement.dataset.theme === 'light' && ZivoDiagrams.state().frameSrc === '/api/diagrams/" + seed.arch_id + "/view?theme=light' && ZivoDiagrams.state().frameLoaded", 8000);
  await sleep(250);

  // Type and preset pickers update state without reloading the current iframe.
  const beforeSelect = await ev("ZivoDiagrams.state().frameSrc");
  await ev("document.querySelector('.dg-type-btn[data-dg-type=workflow]').click()");
  await ev("document.querySelector('.dg-preset-opt[data-dg-preset=blueprint]').click()");
  await sleep(150);
  const picked = await ev("(() => ({ options: ZivoDiagrams.state().options, activeType: document.querySelector('.dg-type-btn.is-active').dataset.dgType, activePreset: document.querySelector('.dg-preset-opt.is-active').dataset.dgPreset, frameSrc: ZivoDiagrams.state().frameSrc, activeCards: document.querySelectorAll('.dg-card.is-current').length }))()");
  check('diagram type and visual style pickers update in place without reloading the canvas',
    picked.options.type === 'workflow' && picked.options.preset === 'blueprint' && picked.activeType === 'workflow' && picked.activePreset === 'blueprint' && picked.frameSrc === beforeSelect && picked.activeCards === 1, JSON.stringify(picked));

  // Mock generation, refine, review chat; real list/detail/view/download/study endpoints stay live.
  await ev(`(async () => {
    window.__dgOrigFetch = window.fetch.bind(window);
    window.__dgPayloads = { generate: [], refine: [], chat: [] };
    const tree = await window.__dgOrigFetch('/api/diagrams/${seed.workflow_id}', { cache: 'no-store' }).then(r => r.json()).then(d => d.diagram);
    window.__dgWorkflow = tree;
    window.__dgRefined = Object.assign({}, tree, { title: 'Water cycle refined', updated_at: new Date().toISOString(), spec: Object.assign({}, tree.spec, { nodes: tree.spec.nodes.concat([{ id: 'collect', lane: 'ground', type: 'success', label: 'Collection', sublabel: 'Rivers and lakes' }]) }) });
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/diagrams/generate') === 0) {
        const payload = JSON.parse(opts.body || '{}');
        window.__dgPayloads.generate.push(payload);
        if (payload.preset === 'cartoon' && window.__dgCartoon) {
          const cartoonDiagram = Object.assign({}, window.__dgCartoon, {
            source_kind: payload.source_kind || 'prompt',
            source_label: 'Water cycle cartoon prompt',
            source_ref: '',
            prompt: payload.prompt || window.__dgCartoon.prompt
          });
          return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: cartoonDiagram, seconds: 1.1 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        const diagram = Object.assign({}, window.__dgWorkflow, {
          source_kind: payload.source_kind, source_label: payload.source_kind === 'note' ? 'Note: Photosynthesis starter' : (payload.source_kind === 'document' ? 'cell-notes.txt' : 'Water cycle prompt'),
          source_ref: payload.source_kind === 'note' ? String(payload.note_id) : (payload.source_kind === 'document' ? String(payload.document_id) : ''),
          prompt: payload.prompt || 'Show the key structure and flow in this source material for a learner.'
        });
        return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: diagram, seconds: 1.2 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/refine') > 0) {
        const refinePayload = JSON.parse(opts.body || '{}');
        window.__dgPayloads.refine.push(refinePayload);
        if (window.__dgCartoon && window.__dgRefinedCartoon && u.indexOf('/api/diagrams/' + window.__dgCartoon.id + '/refine') === 0) {
          return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: window.__dgRefinedCartoon, seconds: 0.7 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: window.__dgRefined, seconds: 0.8 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u === '/api/chat/async' && opts && String(opts.method || '').toUpperCase() === 'POST') {
        window.__dgPayloads.chat.push(JSON.parse(opts.body || '{}'));
        return Promise.resolve(new Response(JSON.stringify({ ok: true, turn_id: 'qa-dg-turn', stream_url: '/api/chat/events?turn_id=qa-dg-turn' }), { status: 202, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/api/chat/events') === 0) {
        const chatReply = { ok: true, reply: 'This diagram shows how the login request moves from the browser through the API and auth service.', audio_b64: null, reasoning_effort: 'quick', quiz: null, diagram: null, diagram_job: null, blocks: [], sources: [], practice_states: {}, review_items: [], assistant_message_id: 901, user_message_id: 900, session_id: 'qa-diagrams-chat', session_title: 'Diagram walkthrough', tts_error: null, timings: {} };
        const sse = 'id: 1\\nevent: answer\\ndata: ' + JSON.stringify({ text: chatReply.reply }) + '\\n\\nid: 2\\nevent: done\\ndata: ' + JSON.stringify(chatReply) + '\\n\\n';
        return Promise.resolve(new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
      }
      return window.__dgOrigFetch(url, opts);
    };
  })()`);

  // Empty prompt validation, then prompt generation.
  await ev("document.getElementById('dgNewDiagramBtn').click()");
  await sleep(180);
  const emptyState = await ev("(() => ({ title: ZivoDiagrams.state().current, empty: !!document.getElementById('dgEmptyState'), refineDisabled: document.getElementById('dgRefineBtn').disabled, gen: !!document.getElementById('dgGenerateBtn') }))()");
  await ev("document.getElementById('dgGenerateBtn').click()");
  await sleep(150);
  const emptyToast = await ev("({ toast: document.getElementById('toast').textContent, payloads: window.__dgPayloads.generate.length })");
  check('New diagram opens the empty canvas, guards an empty prompt and keeps Refine disabled',
    emptyState.title === null && emptyState.empty && emptyState.refineDisabled && emptyState.gen && /Describe what you want to diagram first/.test(emptyToast.toast) && emptyToast.payloads === 0, JSON.stringify({ emptyState, emptyToast }));

  await ev("(() => { const ta = document.getElementById('dgPromptInput'); ta.value = 'Explain the water cycle as a workflow for a middle school student.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('dgGenerateBtn').click()");
  const genDone = await c.waitFor("(() => { const st = ZivoDiagrams.state(); return !st.busy && st.current && st.current.id === " + seed.workflow_id + " && st.current.title === 'Water cycle workflow' && st.frameLoaded && document.getElementById('dgFrame') && document.getElementById('dgPreviewTitle').textContent === 'Water cycle workflow'; })()", 8000);
  const genState = await ev("(() => { const st = ZivoDiagrams.state(); return { payloads: window.__dgPayloads.generate.slice(), current: st.current, options: st.options, frameSrc: st.frameSrc, status: document.getElementById('dgStatus').textContent, saved: document.querySelectorAll('.dg-card').length, activeCard: document.querySelector('.dg-card.is-current') && document.querySelector('.dg-card.is-current').dataset.diagramId, refineEnabled: !document.getElementById('dgRefineBtn').disabled }; })()");
  check('prompt generation sends the chosen type, preset and prompt and swaps in the new interactive diagram',
    genDone && genState.payloads.length === 1 && genState.payloads[0].diagram_type === 'workflow' && genState.payloads[0].preset === 'blueprint' && genState.payloads[0].source_kind === 'prompt' && genState.payloads[0].prompt.includes('water cycle') && genState.current.id === seed.workflow_id && genState.options.type === 'workflow' && genState.options.preset === 'blueprint' && genState.frameSrc === ('/api/diagrams/' + seed.workflow_id + '/view?theme=light') && /Diagram ready/i.test(genState.status) && genState.saved === 2 && String(genState.activeCard) === String(seed.workflow_id) && genState.refineEnabled,
    JSON.stringify(genState));

  // Note sheet source.
  await ev("document.getElementById('dgNewDiagramBtn').click()");
  await sleep(150);
  await ev("document.querySelector('.dg-tab[data-dg-source-tab=note]').click()");
  await sleep(150);
  const noteUi = await ev("(() => ({ select: !!document.getElementById('dgNoteSelect'), options: document.querySelectorAll('#dgNoteSelect option').length, promptId: !!document.getElementById('dgPromptInput'), tabActive: document.querySelector('.dg-tab.is-active').dataset.dgSourceTab }))()");
  await ev("(() => { const s = document.getElementById('dgNoteSelect'); s.value = '" + String(seed.note_id) + "'; s.dispatchEvent(new Event('change', { bubbles: true })); const ta = document.getElementById('dgPromptInput'); ta.value = 'Show only the energy flow.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('dgGenerateBtn').click()");
  const noteGen = await c.waitFor("!ZivoDiagrams.state().busy && window.__dgPayloads.generate.length === 2 && ZivoDiagrams.state().current && ZivoDiagrams.state().current.id === " + seed.workflow_id + " && ZivoDiagrams.state().frameLoaded", 8000);
  const notePayload = await ev("({ payload: window.__dgPayloads.generate[1], st: ZivoDiagrams.state() })");
  check('Note sheet source lists saved notes and sends source_kind note with optional focus',
    noteUi.select && noteUi.options >= 2 && noteUi.promptId && noteUi.tabActive === 'note' && noteGen && notePayload.payload.source_kind === 'note' && String(notePayload.payload.note_id) === String(seed.note_id) && notePayload.payload.prompt === 'Show only the energy flow.' && notePayload.st.current.source_label === 'Note: Photosynthesis starter',
    JSON.stringify({ noteUi, payload: notePayload.payload, current: notePayload.st.current }));

  // Source shelf document.
  await ev("document.getElementById('dgNewDiagramBtn').click()");
  await sleep(150);
  await ev("document.querySelector('.dg-tab[data-dg-source-tab=document]').click()");
  await sleep(150);
  const docUi = await ev("(() => ({ select: !!document.getElementById('dgDocSelect'), options: document.querySelectorAll('#dgDocSelect option').length, tabActive: document.querySelector('.dg-tab.is-active').dataset.dgSourceTab }))()");
  await ev("(() => { const s = document.getElementById('dgDocSelect'); s.value = '" + seed.doc_id + "'; s.dispatchEvent(new Event('change', { bubbles: true })); })()");
  await ev("document.getElementById('dgGenerateBtn').click()");
  const docGen = await c.waitFor("!ZivoDiagrams.state().busy && window.__dgPayloads.generate.length === 3 && ZivoDiagrams.state().frameLoaded", 8000);
  const docPayload = await ev("({ payload: window.__dgPayloads.generate[2], st: ZivoDiagrams.state() })");
  check('Source shelf tab lists shelf documents and sends source_kind document with document_id',
    docUi.select && docUi.options >= 2 && docUi.tabActive === 'document' && docGen && docPayload.payload.source_kind === 'document' && String(docPayload.payload.document_id) === String(seed.doc_id) && docPayload.st.current.source_label === 'cell-notes.txt',
    JSON.stringify({ docUi, payload: docPayload.payload, current: docPayload.st.current }));

  // Refine current diagram (mocked response) and guard empty refine.
  await ev("document.getElementById('dgRefineBtn').click()");
  await sleep(150);
  const emptyRefine = await ev("({ toast: document.getElementById('toast').textContent, count: window.__dgPayloads.refine.length })");
  await ev("(() => { const i = document.getElementById('dgRefineInput'); i.value = 'Add a collection step at the end.'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('dgRefineBtn').click()");
  const refineDone = await c.waitFor("!ZivoDiagrams.state().refineBusy && ZivoDiagrams.state().current && ZivoDiagrams.state().current.title === 'Water cycle refined' && ZivoDiagrams.state().frameLoaded && document.getElementById('dgPreviewTitle').textContent === 'Water cycle refined'", 8000);
  const refineState = await ev("(() => ({ payloads: window.__dgPayloads.refine.slice(), current: ZivoDiagrams.state().current, refineText: ZivoDiagrams.state().refineText, refineEnabled: !document.getElementById('dgRefineBtn').disabled, status: document.getElementById('dgStatus').textContent, cardTitle: (document.querySelector('.dg-card.is-current .dg-card-title') || {}).textContent || '' }))()");
  check('Refine validates input, posts the instruction and updates the current diagram and library card',
    /Describe how you want to refine/.test(emptyRefine.toast) && emptyRefine.count === 0 && refineDone && refineState.payloads.length === 1 && refineState.payloads[0].instruction === 'Add a collection step at the end.' && refineState.current.title === 'Water cycle refined' && refineState.refineText === '' && refineState.refineEnabled && /Diagram refined/i.test(refineState.status) && refineState.cardTitle === 'Water cycle refined',
    JSON.stringify({ emptyRefine, refineState }));

  // Open saved architecture diagram, test Open full, Download HTML/JSON and real endpoints.
  await ev("document.getElementById('dgOpenDiagram" + seed.arch_id + "').click()");
  const reopened = await c.waitFor("ZivoDiagrams.state().current && ZivoDiagrams.state().current.id === " + seed.arch_id + " && ZivoDiagrams.state().frameLoaded && document.getElementById('dgPreviewTitle').textContent === 'HTTPS login flow'", 8000);
  await ev("(() => { window.__dgOpened = null; window.__dgOpen = window.open; window.open = function (url) { window.__dgOpened = String(url); return {}; }; window.__dgHrefs = []; const origClick = HTMLAnchorElement.prototype.click; window.__dgOrigAnchorClick = origClick; HTMLAnchorElement.prototype.click = function () { window.__dgHrefs.push({ href: this.getAttribute('href'), download: this.getAttribute('download') }); }; })()");
  await ev("document.getElementById('dgOpenFullBtn').click()");
  await ev("document.getElementById('dgDownloadHtmlBtn').click()");
  await ev("document.getElementById('dgDownloadJsonBtn').click()");
  await sleep(100);
  const actions = await ev("(() => { const st = ZivoDiagrams.state(); return { opened: window.__dgOpened, hrefs: window.__dgHrefs.slice(), current: st.current.id, frameSrc: st.frameSrc, frameLoaded: st.frameLoaded }; })()");
  await ev("(() => { window.open = window.__dgOpen; HTMLAnchorElement.prototype.click = window.__dgOrigAnchorClick; const projects = window.__dgOrigFetch; return projects('/api/diagrams/" + seed.arch_id + "/download?format=json', { cache: 'no-store' }).then(r => r.json()).then(d => ({ title: d.meta.title, components: d.components.length })); })()");
  const realEndpoints = await ev(`(async () => {
    const base = '/api/diagrams/${seed.arch_id}';
    const [listRes, detailRes, viewRes, jsonRes, htmlRes] = await Promise.all([
      window.__dgOrigFetch('/api/diagrams', { cache: 'no-store' }),
      window.__dgOrigFetch(base, { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/view?theme=light', { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/download?format=json', { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/download?format=html', { cache: 'no-store' })
    ]);
    const list = await listRes.json(); const detail = await detailRes.json(); const json = await jsonRes.json();
    const viewText = await viewRes.text(); const htmlText = await htmlRes.text();
    return {
      listOk: list.ok && list.diagrams.length === 2, detailOk: detail.ok && detail.diagram.title === 'HTTPS login flow',
      viewStatus: viewRes.status, viewType: viewRes.headers.get('content-type') || '', xfo: viewRes.headers.get('x-frame-options') || '', csp: viewRes.headers.get('content-security-policy') || '', viewHasExport: viewText.includes('id="btn-export"'),
      jsonTitle: json.meta && json.meta.title, jsonDisposition: jsonRes.headers.get('content-disposition') || '', htmlStatus: htmlRes.status, htmlHasExport: htmlText.includes('id="btn-export"')
    };
  })()`);
  check('saved Open, Open full view and Download HTML/JSON work; view route allows same-origin framing only and returns self-contained Archify HTML',
    reopened && actions.opened === ('/api/diagrams/' + seed.arch_id + '/view?theme=light') && actions.hrefs.length === 2 && actions.hrefs[0].href === ('/api/diagrams/' + seed.arch_id + '/download?format=html') && actions.hrefs[1].href === ('/api/diagrams/' + seed.arch_id + '/download?format=json') && actions.current === seed.arch_id && actions.frameSrc === ('/api/diagrams/' + seed.arch_id + '/view?theme=light') &&
    realEndpoints.listOk && realEndpoints.detailOk && realEndpoints.viewStatus === 200 && /text\/html/.test(realEndpoints.viewType) && realEndpoints.xfo === 'SAMEORIGIN' && /frame-ancestors 'self'/.test(realEndpoints.csp) && /connect-src 'none'/.test(realEndpoints.csp) && realEndpoints.viewHasExport && realEndpoints.jsonTitle === 'HTTPS login flow' && /attachment/.test(realEndpoints.jsonDisposition) && realEndpoints.htmlStatus === 200 && realEndpoints.htmlHasExport,
    JSON.stringify({ reopened, actions, realEndpoints }));

  // Study handoff for Ask Zivo: real /study document + mocked /api/chat.
  await ev("(() => { if (window.ZivoVoice) ZivoVoice.set(false, { silent: true }); })()");
  await ev("document.getElementById('dgExplainBtn').click()");
  const taught = await c.waitFor("document.body.dataset.page === 'tutor' && window.__dgPayloads.chat.length === 1 && !!document.querySelector('#thread .msg.user .msg-file') && !!document.querySelector('#thread .msg.assistant, #thread .msg.ai', 10000)");
  await sleep(250);
  const handoff = await ev("(() => { const p = window.__dgPayloads.chat[0]; return { page: document.body.dataset.page, attachments: p.attachments, text: p.text, userBubble: (document.querySelector('#thread .msg.user .bubble') || {}).textContent || '', fileChip: (document.querySelector('#thread .msg.user .msg-file') || {}).textContent || '', assistant: (document.querySelector('#thread .msg.assistant .ai-text, #thread .msg.ai .ai-text') || {}).textContent || '', errors: document.querySelectorAll('.error').length }; })()");
  check('Ask Zivo creates a real diagram study document and sends the diagram to the Tutor',
    taught && handoff.page === 'tutor' && Array.isArray(handoff.attachments) && handoff.attachments.length === 1 && /Explain this diagram step by step/.test(handoff.text) && /Explain this diagram step by step/.test(handoff.userBubble) && /\(diagram\)\.txt/.test(handoff.fileChip) && /login request/.test(handoff.assistant) && handoff.errors === 0,
    JSON.stringify(handoff));

  // Saved library two-step delete (delete workflow card; keep architecture current for mobile).
  await ev("navigatePage('diagrams')");
  await c.waitFor("document.body.dataset.page === 'diagrams' && ZivoDiagrams.state().loaded && ZivoDiagrams.state().frameLoaded", 12000);
  await sleep(250);
  await ev("document.querySelector('[data-dg-delete-diagram=\"" + seed.workflow_id + "\"]').click()");
  await sleep(100);
  const delFirst = await ev("({ text: (document.querySelector('[data-dg-delete-diagram=\"" + seed.workflow_id + "\"] span') || {}).textContent || '', cards: document.querySelectorAll('.dg-card').length, danger: document.querySelector('[data-dg-delete-diagram=\"" + seed.workflow_id + "\"]').classList.contains('is-danger') })");
  await ev("document.querySelector('[data-dg-delete-diagram=\"" + seed.workflow_id + "\"]').click()");
  const deleted = await c.waitFor("document.querySelectorAll('.dg-card').length === 1 && ZivoDiagrams.state().diagrams.length === 1 && ZivoDiagrams.state().current && ZivoDiagrams.state().current.id === " + seed.arch_id, 6000);
  const delAfter = await ev("({ cards: document.querySelectorAll('.dg-card').length, toast: document.getElementById('toast').textContent, current: ZivoDiagrams.state().current.id })");
  check('saved diagram cards use two-step delete and keep the other current diagram open',
    delFirst.text === 'Delete?' && delFirst.cards === 2 && delFirst.danger && deleted && delAfter.cards === 1 && /Diagram deleted/.test(delAfter.toast) && delAfter.current === seed.arch_id, JSON.stringify({ delFirst, delAfter }));

  // Mobile dark layout.
  await c.viewport(390, 844, true, 3);
  await c.load('dark');
  await ev("navigatePage('diagrams')");
  const mobReady = await c.waitFor("document.body.dataset.page === 'diagrams' && window.ZivoDiagrams && ZivoDiagrams.state().loaded && ZivoDiagrams.state().frameLoaded && !!document.getElementById('dgFrame')", 12000);
  await sleep(350);
  const mobile = await ev("(() => { const st = ZivoDiagrams.state(); const panel = document.getElementById('dgPanelSlot').getBoundingClientRect(); const preview = document.getElementById('dgPreviewSlot').getBoundingClientRect(); const frame = document.getElementById('dgFrame').getBoundingClientRect(); const toolbar = [...document.querySelectorAll('.dg-toolbar .pg-btn')].map(b => b.getBoundingClientRect()); const strip = document.getElementById('mobilePageStrip'); const stripBtn = strip.querySelector('button[data-page-link=diagrams]'); return { theme: document.documentElement.dataset.theme, frameSrc: st.frameSrc, frameLoaded: st.frameLoaded, docW: document.documentElement.scrollWidth, vw: innerWidth, panelW: Math.round(panel.width), panelLeft: Math.round(panel.left), previewW: Math.round(preview.width), frameW: Math.round(frame.width), frameH: Math.round(frame.height), panelTop: Math.round(panel.top), previewTop: Math.round(preview.top), previewFirst: document.querySelector('.dg-studio').classList.contains('has-current'), toolbarFits: toolbar.every(b => b.right <= innerWidth + 1 && b.left >= -1), stripActive: !!(stripBtn && stripBtn.classList.contains('is-active')), stripVisible: !!strip.offsetWidth, saveVisible: !!document.getElementById('dgSaveState').offsetWidth }; })()");
  check('mobile dark Diagrams studio fits at 390 px with a readable iframe canvas, toolbar, strip and controls',
    mobReady && mobile.theme === 'dark' && mobile.frameSrc === ('/api/diagrams/' + seed.arch_id + '/view?theme=dark') && mobile.frameLoaded && mobile.docW <= mobile.vw + 1 && mobile.panelW <= mobile.vw && mobile.previewW <= mobile.vw && mobile.frameW >= 300 && mobile.panelLeft >= 0 && mobile.previewTop < mobile.panelTop && mobile.previewFirst && mobile.toolbarFits && mobile.stripActive && mobile.stripVisible && mobile.saveVisible,
    JSON.stringify(mobile));
  const mobileFrame = await fEval("(() => ({ theme: document.documentElement.dataset.theme, width: window.innerWidth, hasExport: !!document.getElementById('btn-export'), docW: document.documentElement.scrollWidth }))()");
  check('mobile viewer canvas loads in dark theme inside the iframe without missing toolbar', mobileFrame.theme === 'dark' && mobileFrame.width >= 300 && mobileFrame.hasExport && mobileFrame.docW >= 300, JSON.stringify(mobileFrame));
  await shotClean('diagrams_mobile_dark');

  // Desktop dark fit.
  await c.viewport(1440, 900, false, 1);
  await c.load('dark');
  await ev("navigatePage('diagrams')");
  await c.waitFor("document.body.dataset.page === 'diagrams' && window.ZivoDiagrams && ZivoDiagrams.state().loaded && ZivoDiagrams.state().frameLoaded && !!document.getElementById('dgFrame')", 12000);
  await sleep(300);
  const dark = await ev("(() => { const st = ZivoDiagrams.state(); return { theme: document.documentElement.dataset.theme, frameSrc: st.frameSrc, panelBg: getComputedStyle(document.getElementById('dgPanelSlot')).backgroundColor, cardBg: getComputedStyle(document.getElementById('dgPreviewSlot')).backgroundColor, docW: document.documentElement.scrollWidth, vw: innerWidth, frameW: Math.round(document.getElementById('dgFrame').getBoundingClientRect().width), frameH: Math.round(document.getElementById('dgFrame').getBoundingClientRect().height) }; })()");
  check('desktop dark theme keeps both panels and the interactive canvas readable and overflow-free',
    dark.theme === 'dark' && dark.frameSrc === ('/api/diagrams/' + seed.arch_id + '/view?theme=dark') && dark.panelBg === 'rgb(42, 42, 42)' && dark.cardBg === 'rgb(42, 42, 42)' && dark.docW <= dark.vw + 1 && dark.frameW > 500 && dark.frameH > 500, JSON.stringify(dark));
  await shotClean('diagrams_desktop_dark');

  // Cartoon explainer path: select Cartoon, mock generate/refine with a seeded valid SVG diagram,
  // and exercise the real view/download/study endpoints plus iframe theme sync.
  await ev("setThemeChoice('light')");
  await c.waitFor("document.documentElement.dataset.theme === 'light' && ZivoDiagrams.state().frameLoaded", 8000);
  const cartoon = JSON.parse(seedDb(ADD_CARTOON_SQL));
  await ev("window.__dgCartoon = " + JSON.stringify(cartoon) + "; window.__dgRefinedCartoon = Object.assign({}, window.__dgCartoon, { title: 'Water cycle cartoon refined', updated_at: new Date().toISOString() }); window.__dgRefinedCartoon.spec = JSON.parse(JSON.stringify(window.__dgCartoon.spec)); true");
  await ev(`(async () => {
    window.__dgOrigFetch = window.fetch.bind(window);
    window.__dgPayloads = { generate: [], refine: [], chat: [] };
    window.fetch = function (url, opts) {
      const u = String(url || '');
      if (u.indexOf('/api/diagrams/generate') === 0) {
        const payload = JSON.parse(opts.body || '{}');
        window.__dgPayloads.generate.push(payload);
        const diagram = Object.assign({}, window.__dgCartoon, {
          source_kind: payload.source_kind || 'prompt',
          source_label: 'Water cycle cartoon prompt',
          source_ref: '',
          prompt: payload.prompt || window.__dgCartoon.prompt
        });
        return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: diagram, seconds: 1.1 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      if (u.indexOf('/refine') > 0) {
        window.__dgPayloads.refine.push(JSON.parse(opts.body || '{}'));
        return Promise.resolve(new Response(JSON.stringify({ ok: true, diagram: window.__dgRefinedCartoon, seconds: 0.7 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
      }
      return window.__dgOrigFetch(url, opts);
    };
  })()`);
  await ev("ZivoDiagrams.load()");
  await c.waitFor("ZivoDiagrams.state().loaded && !ZivoDiagrams.state().loading && ZivoDiagrams.state().diagrams.length === 2", 8000);
  await sleep(200);
  await ev("document.getElementById('dgNewDiagramBtn').click()");
  await sleep(150);
  await ev("document.querySelector('.dg-preset-opt[data-dg-preset=cartoon]').click()");
  await sleep(150);
  const cartoonPick = await ev("(() => { const note = document.getElementById('dgCartoonNote'); const empty = document.getElementById('dgEmptyState'); return { preset: ZivoDiagrams.state().options.preset, active: document.querySelector('.dg-preset-opt.is-active').dataset.dgPreset, noteHidden: note ? note.hidden : null, noteText: note ? note.textContent : '', hasEmpty: !!empty, emptyText: empty ? empty.textContent : '', types: document.querySelectorAll('.dg-type-btn').length }; })()");
  await shotClean('diagrams_empty_cartoon');
  const cartoonPickOk = cartoonPick.preset === 'cartoon' && cartoonPick.active === 'cartoon' && cartoonPick.noteHidden === false && /kid-friendly illustrated scene/i.test(cartoonPick.noteText) && cartoonPick.hasEmpty && /cartoon explainer/i.test(cartoonPick.emptyText) && /friendly illustrated scene/i.test(cartoonPick.emptyText) && cartoonPick.types === 10;
  await ev("(() => { const ta = document.getElementById('dgPromptInput'); ta.value = 'Show the water cycle with a friendly water drop and a smiling cloud.'; ta.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('dgGenerateBtn').click()");
  const cartoonGen = await c.waitFor("(() => { const st = ZivoDiagrams.state(); return !st.busy && st.current && st.current.id === " + cartoon.id + " && st.current.preset === 'cartoon' && st.frameLoaded && !!document.getElementById('dgFrame'); })()", 10000);
  await sleep(250);
  const cartoonGenState = await ev("(() => { const st = ZivoDiagrams.state(); const card = document.getElementById('dgPreviewSlot'); const note = document.getElementById('dgCartoonNote'); const payload = window.__dgPayloads.generate[window.__dgPayloads.generate.length - 1]; return { preset: st.options.preset, currentId: st.current && st.current.id, currentPreset: st.current && st.current.preset, title: document.getElementById('dgPreviewTitle').textContent, frameSrc: st.frameSrc, frameLoaded: st.frameLoaded, status: document.getElementById('dgStatus').textContent, noteHidden: note ? note.hidden : null, chips: [...card.querySelectorAll('.dg-chip')].map(c => c.textContent), powered: (card.querySelector('.dg-powered') || {}).textContent || '', kicker: (card.querySelector('.dg-kicker') || {}).textContent || '', cards: document.querySelectorAll('.dg-card').length, jargonFree: !/Archify|\bPi\b/.test(document.getElementById('pageDiagrams').innerText), payload: payload }; })()");
  const cartoonFrame = await fEval("(() => { const svg = document.querySelector('.cc-card svg'); const texts = [...document.querySelectorAll('.cc-card svg text')]; const fontAttrs = texts.map(t => parseFloat(t.getAttribute('font-size') || '0')); return { title: document.title, theme: document.body ? document.body.dataset.theme : '', hasCard: !!document.querySelector('.cc-card'), pill: (document.querySelector('.cc-pill') || {}).textContent || '', hasSvg: !!svg, viewBox: svg ? svg.getAttribute('viewBox') : '', labels: texts.map(t => t.textContent), minFont: fontAttrs.length ? Math.min(...fontAttrs) : 0, circles: document.querySelectorAll('.cc-card svg circle').length, scripts: document.querySelectorAll('script').length, images: document.querySelectorAll('svg image, img').length, unsafe: document.querySelectorAll('.cc-card svg [style], .cc-card svg script, .cc-card svg foreignObject').length, externalLinks: document.querySelectorAll('a[href^=http], svg [href^=http]').length, bodyBg: getComputedStyle(document.body).backgroundColor }; })()");
  check('Cartoon style picker updates the empty state with an explainer note and generates a friendly cartoon scene in the viewer',
    cartoonPickOk && cartoonGen && cartoonGenState.preset === 'cartoon' && cartoonGenState.currentId === cartoon.id && cartoonGenState.currentPreset === 'cartoon' && cartoonGenState.title === 'Water drop and cloud' && cartoonGenState.frameSrc === ('/api/diagrams/' + cartoon.id + '/view?theme=light') && cartoonGenState.frameLoaded && /Cartoon explainer ready/i.test(cartoonGenState.status) && cartoonGenState.noteHidden === false && cartoonGenState.chips.includes('Cartoon') && cartoonGenState.powered === 'Made with Zivo' && cartoonGenState.kicker === 'Cartoon explainer' && cartoonGenState.cards === 2 && cartoonGenState.jargonFree &&
    cartoonGenState.payload && cartoonGenState.payload.preset === 'cartoon' && /water cycle/i.test(cartoonGenState.payload.prompt || '') &&
    cartoonFrame.title === 'Water drop and cloud' && cartoonFrame.theme === 'light' && cartoonFrame.hasCard && cartoonFrame.pill === 'Cartoon explainer' && cartoonFrame.hasSvg && cartoonFrame.viewBox === '0 0 480 300' && cartoonFrame.labels.length === 4 && cartoonFrame.labels.includes('Cloud') && cartoonFrame.labels.includes('Rain falls') && cartoonFrame.labels.includes('Water travels up') && cartoonFrame.minFont >= 21 && cartoonFrame.circles >= 6 && cartoonFrame.scripts === 0 && cartoonFrame.images === 0 && cartoonFrame.unsafe === 0 && cartoonFrame.externalLinks === 0,
    JSON.stringify({ cartoonPick, cartoonGenState, cartoonFrame }));

  const realCartoon = await ev(`(async () => {
    const base = '/api/diagrams/${cartoon.id}';
    const [vd, jd, hd, sd] = await Promise.all([
      window.__dgOrigFetch(base + '/view?theme=dark', { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/download?format=json', { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/download?format=html&theme=light', { cache: 'no-store' }),
      window.__dgOrigFetch(base + '/study', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
    ]);
    const viewText = await vd.text(); const json = await jd.json(); const htmlText = await hd.text(); const study = await sd.json();
    let docText = '';
    if (study.ok && study.document && study.document.id) {
      const dr = await window.__dgOrigFetch('/api/documents/' + study.document.id + '?include_text=1', { cache: 'no-store' });
      const dj = await dr.json();
      docText = (dj.document && dj.document.text) || '';
    }
    return {
      viewStatus: vd.status, viewType: vd.headers.get('content-type') || '', xfo: vd.headers.get('x-frame-options') || '', csp: vd.headers.get('content-security-policy') || '',
      viewDark: viewText.includes('data-theme="dark"') && viewText.includes('cc-card') && viewText.includes('Water travels up') && !viewText.includes('<script') && !viewText.includes('zivo-viewer-fit'),
      jsonKind: json.kind, jsonPreset: json.meta && json.meta.visual_preset, jsonHasSvg: !!(json.svg && json.svg.includes('<title>Water drop and cloud</title>')), jsonDisposition: jd.headers.get('content-disposition') || '',
      htmlStatus: hd.status, htmlLight: htmlText.includes('data-theme="light"') && htmlText.includes('cc-card') && !htmlText.includes('<script'), htmlDisposition: hd.headers.get('content-disposition') || '',
      studyStatus: sd.status, studyFilename: (study.document && study.document.filename) || '', deduped: study.deduped,
      docHasHeader: docText.includes('[Generated cartoon explainer from Zivo Diagrams studio]'), docHasPreset: docText.includes('Visual preset: Cartoon'), docHasLabels: docText.includes('Rain falls') && docText.includes('Water travels up')
    };
  })()`);
  await shotClean('diagrams_cartoon_light');
  check('Cartoon view, HTML/JSON download and study document work through the real routes with framing headers and plain text labels',
    realCartoon.viewStatus === 200 && /text\/html/.test(realCartoon.viewType) && realCartoon.xfo === 'SAMEORIGIN' && /frame-ancestors 'self'/.test(realCartoon.csp) && /connect-src 'none'/.test(realCartoon.csp) && realCartoon.viewDark &&
    realCartoon.jsonKind === 'cartoon' && realCartoon.jsonPreset === 'cartoon' && realCartoon.jsonHasSvg && /Water-drop-and-cloud\.json/.test(realCartoon.jsonDisposition) &&
    realCartoon.htmlStatus === 200 && realCartoon.htmlLight && /Water-drop-and-cloud\.html/.test(realCartoon.htmlDisposition) &&
    realCartoon.studyStatus === 200 && /\(diagram\)\.txt$/.test(realCartoon.studyFilename) && realCartoon.deduped === false && realCartoon.docHasHeader && realCartoon.docHasPreset && realCartoon.docHasLabels,
    JSON.stringify(realCartoon));

  await ev("setThemeChoice('dark')");
  const cartoonDarkReady = await c.waitFor("document.documentElement.dataset.theme === 'dark' && ZivoDiagrams.state().current && ZivoDiagrams.state().current.id === " + cartoon.id + " && ZivoDiagrams.state().frameSrc === '/api/diagrams/" + cartoon.id + "/view?theme=dark' && ZivoDiagrams.state().frameLoaded", 8000);
  await sleep(200);
  const cartoonDarkFrame = await fEval("(() => ({ theme: document.body ? document.body.dataset.theme : '', bodyBg: getComputedStyle(document.body).backgroundColor, pill: (document.querySelector('.cc-pill') || {}).textContent || '', hasCard: !!document.querySelector('.cc-card'), hasSvg: !!document.querySelector('.cc-card svg') }))()");
  check('outer Dark theme switches the cartoon iframe to ?theme=dark and the calm card follows without errors',
    cartoonDarkReady && cartoonDarkFrame.theme === 'dark' && cartoonDarkFrame.bodyBg === 'rgb(23, 23, 23)' && cartoonDarkFrame.pill === 'Cartoon explainer' && cartoonDarkFrame.hasCard && cartoonDarkFrame.hasSvg, JSON.stringify(cartoonDarkFrame));
  await shotClean('diagrams_cartoon_dark');

  await ev("setThemeChoice('light')");
  await c.waitFor("document.documentElement.dataset.theme === 'light' && ZivoDiagrams.state().current && ZivoDiagrams.state().current.id === " + cartoon.id + " && ZivoDiagrams.state().frameSrc === '/api/diagrams/" + cartoon.id + "/view?theme=light' && ZivoDiagrams.state().frameLoaded", 8000);
  await sleep(150);
  await ev("(() => { const i = document.getElementById('dgRefineInput'); i.value = 'Add a smiling sun and keep the labels short.'; i.dispatchEvent(new Event('input', { bubbles: true })); })()");
  await ev("document.getElementById('dgRefineBtn').click()");
  const cartoonRefined = await c.waitFor("!ZivoDiagrams.state().refineBusy && ZivoDiagrams.state().current && ZivoDiagrams.state().current.title === 'Water cycle cartoon refined' && ZivoDiagrams.state().frameLoaded", 8000);
  await sleep(200);
  const cartoonRefineState = await ev("(() => { const st = ZivoDiagrams.state(); const payload = window.__dgPayloads.refine[window.__dgPayloads.refine.length - 1]; return { payload: payload, title: st.current && st.current.title, preset: st.current && st.current.preset, status: document.getElementById('dgStatus').textContent, frameSrc: st.frameSrc, frameLoaded: st.frameLoaded, cardTitle: (document.querySelector('.dg-card.is-current .dg-card-title') || {}).textContent || '', refineDisabled: document.getElementById('dgRefineBtn').disabled, refinePlaceholder: document.getElementById('dgRefineInput').placeholder }; })()");
  check('Cartoon explainer refinement posts the instruction, updates the saved card and preview title, and keeps the cartoon viewer',
    cartoonRefined && cartoonRefineState.payload && cartoonRefineState.payload.instruction === 'Add a smiling sun and keep the labels short.' && cartoonRefineState.title === 'Water cycle cartoon refined' && cartoonRefineState.preset === 'cartoon' && /Diagram refined/i.test(cartoonRefineState.status) && cartoonRefineState.frameSrc === ('/api/diagrams/' + cartoon.id + '/view?theme=light') && cartoonRefineState.frameLoaded && cartoonRefineState.cardTitle === 'Water cycle cartoon refined' && cartoonRefineState.refineDisabled === false && /smiling sun/i.test(cartoonRefineState.refinePlaceholder),
    JSON.stringify(cartoonRefineState));

  check('no uncaught page exceptions', c.errors.length === 0, c.errors.join(' | ').slice(0, 400));
  check('no console errors', c.consoleErrors.length === 0, c.consoleErrors.join(' | ').slice(0, 400));
  check('no failed network requests', c.netFail.filter(x => !/progress\?/.test(x) && !/\/api\/progress/.test(x)).length === 0, c.netFail.join(' | ').slice(0, 400));
  console.log('SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  c.close();
  try { seedDb(CLEAN_SQL); } catch (e) { console.log('cleanup warning', e.message); }
  process.exit(fail ? 1 : 0);
}
main().catch(async e => { console.error('QA FATAL', e); try { seedDb(CLEAN_SQL); } catch (err) {} process.exit(2); });
