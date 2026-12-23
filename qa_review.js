#!/usr/bin/env node
/* Learning Ledger + Review Queue QA (headless Chrome via CDP + real Postgres test DB).
 *
 * Covers:
 *  - sidebar Review button + due badge, flat modal a11y/focus/body lock, flat materials (light+dark)
 *  - mixed review room: interleaved topics, server-graded quiz (wrong + correct), flashcards (Show answer,
 *    card tap, again/hard/good/easy), DB attempts/reschedules, badge/counts, completion box, Done focus restore
 *  - caught-up state, Practice all, mocked empty-all state ("Nothing to review yet")
 *  - Learning map: 4 stats, topic mastery bars + strong/due/accuracy, recent attempt pills, tab switching
 *  - shortcut suppression, Tab trap (+ Shift+Tab wrap), Escape + backdrop close / inside click
 *  - inline chat flashcard deck persistence (pre-graded hydration, Got it / Again posting, reload, Review all again)
 *  - live history quiz -> POST /api/quiz_answer enrichment + pending note + session detail review_items
 *  - responsive 390x844 + 280x653 dark (panel fit, overflow, usable controls, stacked topic rows, flat audit)
 *  - XSS escaping of topic/question/options/deck in room + map
 *
 * Only creates/deletes chat_sessions with id prefix qa-review-. Foreign due review items are parked
 * temporarily (due_at pushed out) and restored exactly on exit. A dedicated Chrome tab is created via /json/new.
 *
 * Run: ZIVO_URL=http://127.0.0.1:8790 CDP_URL=http://127.0.0.1:9222 ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test node qa_review.js
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const APP = process.env.ZIVO_URL || 'http://127.0.0.1:8790';
const CDP = process.env.CDP_URL || 'http://127.0.0.1:9222';
const OUT = '/tmp/zivo_review_qa';
const PARK_FILE = '/tmp/zivo_review_qa_parked.json';
fs.mkdirSync(OUT, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + detail : '')); }
  else { fail++; failures.push(name + (detail ? ' - ' + detail : '')); console.log('FAIL  ' + name + (detail ? '  ' + detail : '')); }
}
const J = (o, n = 420) => { let s; try { s = typeof o === 'string' ? o : JSON.stringify(o); } catch (e) { s = String(o); } return s.length > n ? s.slice(0, n) + '…' : s; };
const norm = s => String(s || '').replace(/\s+/g, ' ').trim();

// ── Postgres helper (history_db) ──────────────────────────────────────────
const PY = path.join(process.cwd(), '.venv', 'bin', 'python');
const DB_PY = `
import json, sys, os
from datetime import datetime, timezone
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db
spec = json.loads(sys.argv[1])
cmd = spec.get('cmd')

def conv(v):
    if isinstance(v, datetime):
        return v.isoformat()
    return v

def item_out(r, now):
    d = {k: conv(v) for k, v in dict(r).items()}
    d['due'] = True if r.get('due_at') is None else (r['due_at'] <= now)
    return d

if cmd == 'reset':
    with history_db._connect() as conn:
        conn.execute("DELETE FROM chat_sessions WHERE id LIKE 'qa-review-%'")
        left_i = conn.execute("SELECT count(*) AS c FROM review_items WHERE source_session_id LIKE 'qa-review-%'").fetchone()['c']
        left_a = conn.execute("SELECT count(*) AS c FROM review_attempts WHERE session_id LIKE 'qa-review-%'").fetchone()['c']
    print(json.dumps({'ok': True, 'left_items': int(left_i), 'left_attempts': int(left_a)}))

elif cmd == 'seed':
    out = []
    for s in spec['sessions']:
        mids = []
        for t in s['turns']:
            saved = history_db.save_turn(s['id'], t['user'], t['reply'], quiz=t.get('quiz'), blocks=t.get('blocks'))
            mids.append(saved['assistant_message_id'])
        for g in s.get('grades', []):
            res = history_db.record_flashcard_grade(message_id=mids[g.get('turn', 0)], block_index=g['block_index'], card_index=g['card_index'], grade=g['grade'])
            if not res:
                raise SystemExit('grade failed: %r' % (g,))
        out.append({'id': s['id'], 'mids': mids})
    print(json.dumps({'ok': True, 'sessions': out}))

elif cmd == 'park_foreign':
    parked = []
    with history_db._connect() as conn:
        with conn.transaction():
            rows = conn.execute(
                "SELECT id, due_at FROM review_items WHERE source_session_id NOT LIKE 'qa-review-%' "
                "AND due_at <= now() + interval '3 hours' AND due_at < now() + interval '9 years' FOR UPDATE"
            ).fetchall()
            for r in rows:
                parked.append({'id': int(r['id']), 'due_at': r['due_at'].isoformat()})
                conn.execute("UPDATE review_items SET due_at = now() + interval '10 years' WHERE id = %s", (int(r['id']),))
    print(json.dumps({'ok': True, 'parked': parked}))

elif cmd == 'restore_foreign':
    restored = 0
    with history_db._connect() as conn:
        with conn.transaction():
            for p in spec.get('parked', []):
                cur = conn.execute(
                    "UPDATE review_items SET due_at = %s WHERE id = %s AND due_at > now() + interval '9 years'",
                    (p['due_at'], int(p['id'])),
                )
                restored += cur.rowcount or 0
    print(json.dumps({'ok': True, 'restored': restored}))

elif cmd == 'items':
    now = datetime.now(timezone.utc)
    where = []; params = []
    if spec.get('session'):
        where.append('source_session_id = %s'); params.append(spec['session'])
    if spec.get('id') is not None:
        where.append('id = %s'); params.append(int(spec['id']))
    sql = 'SELECT * FROM review_items' + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY id ASC'
    with history_db._connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    print(json.dumps({'ok': True, 'items': [item_out(r, now) for r in rows]}))

elif cmd == 'attempts':
    where = []; params = []
    if spec.get('session'):
        where.append('a.session_id = %s'); params.append(spec['session'])
    if spec.get('item_id') is not None:
        where.append('a.item_id = %s'); params.append(int(spec['item_id']))
    sql = ("SELECT a.*, ri.topic, ri.prompt FROM review_attempts a JOIN review_items ri ON ri.id = a.item_id "
           + ('WHERE ' + ' AND '.join(where) + ' ' if where else '') + 'ORDER BY a.id ASC')
    with history_db._connect() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    out = []
    for r in rows:
        d = {k: conv(v) for k, v in dict(r).items()}
        out.append(d)
    print(json.dumps({'ok': True, 'attempts': out}))

elif cmd == 'meta':
    sid = spec['session']
    with history_db._connect() as conn:
        srow = conn.execute("SELECT id, title, metadata, preview, message_count FROM chat_sessions WHERE id = %s", (sid,)).fetchone()
        mrows = conn.execute("SELECT id, role, quiz_answer, quiz_answered_at, quiz, blocks FROM messages WHERE session_id = %s ORDER BY turn_index ASC, id ASC", (sid,)).fetchall()
    if not srow:
        print(json.dumps({'ok': False, 'error': 'not found'}))
    else:
        msgs = []
        for m in mrows:
            d = {k: conv(v) for k, v in dict(m).items() if k not in ('quiz', 'blocks')}
            d['has_quiz'] = bool(m.get('quiz'))
            d['block_types'] = [b.get('type') for b in (m.get('blocks') or []) if isinstance(b, dict)]
            msgs.append(d)
        print(json.dumps({'ok': True, 'session': {'id': srow['id'], 'title': srow['title'], 'metadata': srow['metadata']}, 'messages': msgs}))

elif cmd == 'delete':
    ids = [i for i in spec.get('sessions', []) if str(i).startswith('qa-review-')]
    with history_db._connect() as conn:
        for sid in ids:
            conn.execute("DELETE FROM chat_sessions WHERE id = %s", (sid,))
    print(json.dumps({'ok': True, 'deleted': ids}))

else:
    raise SystemExit('unknown cmd ' + str(cmd))
`;
function db(spec) {
  const out = execFileSync(PY, ['-c', DB_PY, JSON.stringify(spec)], { cwd: process.cwd(), encoding: 'utf8', timeout: 60000 });
  const line = out.trim().split('\n').pop();
  return JSON.parse(line);
}

// ── HTTP API helpers ──────────────────────────────────────────────────────
const apiGet = async p => { const r = await fetch(APP + p, { cache: 'no-store' }); return { status: r.status, body: await r.json().catch(() => ({})) }; };
const apiPost = async (p, payload) => { const r = await fetch(APP + p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); return { status: r.status, body: await r.json().catch(() => ({})) }; };
const getSummary = async () => (await apiGet('/api/review/summary')).body.summary;

// ── Fixtures ──────────────────────────────────────────────────────────────
const RUN = 'qa-review-' + Date.now().toString(36);
const ALPHA = RUN + '-alpha', BETA = RUN + '-beta', DECK = RUN + '-deck', LIVE = RUN + '-live', RESP = RUN + '-resp', XSS = RUN + '-xss';
const TOPIC_A = 'qa-review alpha: equivalent fractions';
const TOPIC_B = 'qa-review beta: photosynthesis light reactions';
const TOPIC_RESP = 'qa-review resp: responsive review room';
const XSS_TOPIC = '<img src=x onerror=window.__x=1> topic';
const QUIZ_A = { question: 'Which fraction is equivalent to 1/2?', options: ['2/3', '3/6', '4/5', '1/4'], answer: 1, explanation: 'Multiplying numerator and denominator by 3 turns 1/2 into 3/6.' };
const FC_A = { type: 'flashcards', title: 'Equivalent fractions deck', cards: [
  { front: 'qa-alpha card 0: What is 2/4 simplified?', back: '1/2' },
  { front: 'qa-alpha card 1: What is 1/3 of 9?', back: '3' },
  { front: 'qa-alpha card 2: What is 3/4 as a decimal?', back: '0.75' },
] };
const QUIZ_B = { question: 'Where do the light reactions of photosynthesis take place?', options: ['Stroma', 'Mitochondria', 'Thylakoid membranes', 'Cytoplasm'], answer: 2, explanation: 'Light-dependent reactions happen in the thylakoid membranes of the chloroplast.' };
const FC_B = { type: 'flashcards', title: 'Light reactions deck', cards: [
  { front: 'qa-beta card 0: Which gas is released by the light reactions?', back: 'Oxygen' },
  { front: 'qa-beta card 1: What energy molecule do chloroplasts make?', back: 'ATP' },
] };
const DECK_CARDS = { type: 'flashcards', title: 'Deck persistence', cards: [
  { front: 'Deck card one front', back: 'Deck card one back' },
  { front: 'Deck card two front', back: 'Deck card two back' },
  { front: 'Deck card three front', back: 'Deck card three back' },
] };
const QUIZ_LIVE = { question: 'Which organelle makes most of the cell ATP?', options: ['Nucleus', 'Ribosome', 'Golgi body', 'Mitochondria'], answer: 3, explanation: 'Mitochondria make most of the cell ATP through respiration.' };
const QUIZ_RESP = { question: 'What is 7 x 8?', options: ['54', '56', '64', '48'], answer: 1, explanation: '7 times 8 equals 56.' };
const FC_RESP = { type: 'flashcards', title: 'Responsive deck', cards: [
  { front: 'Resp card one front question text', back: 'Resp card one back' },
  { front: 'Resp card two front question text', back: 'Resp card two back' },
] };
const XSS_QUIZ = { question: 'Which option is safe? <img src=x onerror="window.__x=2">', options: ['<script>window.__x=3</script>', '<b>plain bold text</b>', '<svg onload=window.__x=4>', 'Safe & sound'], answer: 3, explanation: '<img src=x onerror="window.__x=5"> explanation stays text.' };
const XSS_FC = { type: 'flashcards', title: '<img src=x onerror=window.__x=6> deck', cards: [
  { front: 'Card <img src=x onerror=window.__x=7> front', back: '<b onmouseover=window.__x=8>Back</b> & answer' },
  { front: 'Card two <script>window.__x=9</script>', back: 'Back two' },
] };

// ── Main ──────────────────────────────────────────────────────────────────
(async () => {
  let ws = null, targetId = null, parked = [];
  let cleanedUp = false, exitCode = 0;
  const saveParked = () => { try { fs.writeFileSync(PARK_FILE, JSON.stringify(parked)); } catch (e) {} };
  const parkForeign = () => {
    const r = db({ cmd: 'park_foreign' });
    if (r.parked && r.parked.length) { parked.push(...r.parked); saveParked(); }
    return r.parked ? r.parked.length : 0;
  };
  const restoreParked = () => {
    let list = parked.slice();
    if (fs.existsSync(PARK_FILE)) { try { list = list.concat(JSON.parse(fs.readFileSync(PARK_FILE, 'utf8')) || []); } catch (e) {} }
    const seen = new Set(); const uniq = [];
    list.forEach(p => { if (p && p.id != null && !seen.has(p.id)) { seen.add(p.id); uniq.push(p); } });
    if (uniq.length) { try { db({ cmd: 'restore_foreign', parked: uniq }); } catch (e) { console.log('restore warning: ' + e.message); } }
    parked = [];
    try { if (fs.existsSync(PARK_FILE)) fs.unlinkSync(PARK_FILE); } catch (e) {}
  };
  const cleanup = () => {
    if (cleanedUp) return; cleanedUp = true;
    try { restoreParked(); } catch (e) { console.log('cleanup warning (restore): ' + e.message); }
    try { db({ cmd: 'reset' }); } catch (e) { console.log('cleanup warning (reset): ' + e.message); }
  };
  process.on('exit', () => { try { cleanup(); } catch (e) {} });

  try {
    // ── 0. Setup: restore leftovers, reset qa-review-%, seed alpha + beta ──
    if (fs.existsSync(PARK_FILE)) restoreParked(); // recover from a previously crashed run
    const reset0 = db({ cmd: 'reset' });
    const seed0 = db({ cmd: 'seed', sessions: [
      { id: ALPHA, turns: [{ user: TOPIC_A, reply: 'Equivalent fractions name the same part of a whole. Multiply or divide the top and bottom by the same number.', quiz: QUIZ_A, blocks: [FC_A] }] },
      { id: BETA, turns: [{ user: TOPIC_B, reply: 'The light reactions happen in the thylakoid membranes and release oxygen while making ATP and NADPH.', quiz: QUIZ_B, blocks: [FC_B] }] },
    ] });
    const alphaMid = seed0.sessions.find(s => s.id === ALPHA).mids[0];
    const betaMid = seed0.sessions.find(s => s.id === BETA).mids[0];
    const alphaItems0 = db({ cmd: 'items', session: ALPHA }).items;
    const betaItems0 = db({ cmd: 'items', session: BETA }).items;
    const alphaQuizId = alphaItems0.find(i => i.kind === 'quiz').id;
    const betaQuizId = betaItems0.find(i => i.kind === 'quiz').id;
    const alphaCardIds = [0, 1, 2].map(n => alphaItems0.find(i => i.kind === 'flashcard' && i.card_index === n).id);
    const betaCardIds = [0, 1].map(n => betaItems0.find(i => i.kind === 'flashcard' && i.card_index === n).id);
    console.log('# seeded ' + ALPHA + ' (' + alphaQuizId + ', cards ' + alphaCardIds.join(',') + ') and ' + BETA + ' (' + betaQuizId + ', cards ' + betaCardIds.join(',') + '); reset left=' + reset0.left_items + '/' + reset0.left_attempts);

    // Session detail shape + fresh deck check (before opening the review room)
    const detailAlpha = await apiGet('/api/sessions/' + ALPHA);
    const msgA = (detailAlpha.body.messages || []).find(m => m.role === 'assistant') || {};
    const riA = msgA.review_items || [];
    check('GET /api/sessions/<id> exposes review_items on assistant messages (1 quiz + 3 flashcards, no answer spoilers, all new)',
      detailAlpha.status === 200 && detailAlpha.body.ok === true && riA.length === 4 &&
      riA.map(r => r.kind).join(',') === 'quiz,flashcard,flashcard,flashcard' &&
      riA.map(r => r.card_index).join(',') === ',0,1,2' && riA[0].topic === TOPIC_A && riA.every(r => r.last_grade === null && r.reps === 0 && r.status === 'new') &&
      riA.every(r => !('answer' in r) && !('explanation' in r) && !('options' in r) && !('answer_text' in r)),
      J({ n: riA.length, kinds: riA.map(r => r.kind), keys: Object.keys(riA[0] || {}) }));

    // ── CDP: dedicated tab via /json/new ──────────────────────────────────
    const created = await (await fetch(CDP + '/json/new?about:blank', { method: 'PUT' })).json();
    if (!created || !created.webSocketDebuggerUrl) throw new Error('no CDP page');
    targetId = created.id;
    ws = new WebSocket(created.webSocketDebuggerUrl); await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pend = new Map(); const errors = []; const consoleErrors = [];
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); return; }
      if (m.method === 'Runtime.exceptionThrown') errors.push((m.params.exceptionDetails && (m.params.exceptionDetails.text || (m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description))) || 'exception');
      if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') consoleErrors.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 260));
    };
    const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; pend.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
    const ev = async expression => { const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 700)); return r.result ? r.result.value : undefined; };
    const shot = async name => { try { const r = await send('Page.captureScreenshot', { format: 'png', fromSurface: true }); fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(r.data, 'base64')); } catch (e) {} };
    const bring = () => send('Page.bringToFront').catch(() => {});
    const viewport = (w, h, mobile = false, dpr = 1) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: !!mobile });
    const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (e) {} await sleep(60); } return false; };
    const waitReady = async () => { for (let k = 0; k < 100; k++) { await sleep(100); try { if ((await ev('document.readyState')) === 'complete' && (await ev('typeof state')) === 'string' && (await ev('typeof window.ZivoReview')) === 'object') break; } catch (e) {} } await sleep(600); };
    let loadSeq = 0;
    const load = async (hash = '', opts = {}) => {
      const theme = opts.theme || 'light';
      try { await ev("try{localStorage.setItem('zivo-theme'," + JSON.stringify(theme) + ");localStorage.setItem('zivo-sidebar-collapsed','0');}catch(e){}"); } catch (e) {}
      await send('Page.navigate', { url: APP + '/?qa=review' + (++loadSeq) + (hash ? '#' + hash : '') });
      await waitReady(); await bring(); await sleep(100);
    };

    // Real input helpers
    const mouseClick = async (x, y) => {
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', buttons: 0 });
      await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
      await sleep(50);
    };
    const clickSel = async sel => {
      let pos = null;
      for (let attempt = 0; attempt < 4; attempt++) {
        pos = await ev(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return { err: 'missing' }; el.scrollIntoView({ block: 'center', inline: 'center' }); const r = el.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const hit = document.elementFromPoint(x, y); return { x, y, w: r.width, h: r.height, top: r.top, left: r.left, bottom: r.bottom, right: r.right, vw: innerWidth, vh: innerHeight, disabled: !!el.disabled, selfHit: hit === el || (hit && el.contains(hit)), hit: hit ? (hit.tagName + (hit.id ? '#' + hit.id : '') + (typeof hit.className === 'string' ? '.' + hit.className.split(/\\s+/).slice(0, 2).join('.') : '')) : null }; })()`);
        if (!pos || pos.err) throw new Error('clickSel: missing ' + sel);
        if (pos.selfHit && pos.w > 0 && pos.h > 0 && pos.x >= 0 && pos.x <= pos.vw && pos.y >= 0 && pos.y <= pos.vh) break;
        await sleep(140);
      }
      if (!pos || pos.err || !pos.selfHit) console.log('  [clickSel warning] ' + sel + ' -> ' + J(pos, 240));
      await mouseClick(pos.x, pos.y); await sleep(40);
      return pos;
    };
    const clickText = async (scopeSel, text) => {
      const pos = await ev(`(() => { const root = document.querySelector(${JSON.stringify(scopeSel)}); if (!root) return { err: 'no root' }; const els = Array.from(root.querySelectorAll('button, a, [role="tab"]')); const el = els.find(b => (b.textContent || '').replace(/\\s+/g, ' ').trim() === ${JSON.stringify(text)}); if (!el) return { err: 'no button', have: els.map(b => (b.textContent || '').replace(/\\s+/g, ' ').trim()) }; el.scrollIntoView({ block: 'center', inline: 'center' }); const r = el.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2; const hit = document.elementFromPoint(x, y); return { x, y, w: r.width, h: r.height, id: el.id || '', cls: el.className || '', selfHit: hit === el || (hit && el.contains(hit)), vw: innerWidth, vh: innerHeight, yOk: y >= 0 && y <= innerHeight }; })()`);
      if (!pos || pos.err || pos.w < 1) throw new Error('clickText failed: ' + JSON.stringify(pos));
      if (!pos.selfHit || !pos.yOk) console.log('  [clickText warning] ' + text + ' -> ' + J(pos, 240));
      await mouseClick(pos.x, pos.y); await sleep(50);
      return pos;
    };
    const keyInfo = { g: ['g', 'KeyG', 71], p: ['p', 'KeyP', 80], Tab: ['Tab', 'Tab', 9], Escape: ['Escape', 'Escape', 27], '?': ['?', 'Slash', 191] };
    const key = async (name, mods = []) => {
      const info = keyInfo[name] || [name, 'Key' + String(name).toUpperCase(), 0];
      let modifiers = 0; if (mods.includes('meta')) modifiers |= 4; if (mods.includes('ctrl')) modifiers |= 2; if (mods.includes('shift')) modifiers |= 8; if (mods.includes('alt')) modifiers |= 1;
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2], modifiers });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: info[0], code: info[1], windowsVirtualKeyCode: info[2], nativeVirtualKeyCode: info[2], modifiers });
      await sleep(110);
    };

    // ── Page snapshots & audits ───────────────────────────────────────────
    const overlaySnap = () => ev(`(() => {
      const q = s => document.querySelector(s), qa = s => Array.from(document.querySelectorAll(s));
      const rr = el => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: Math.round(r.left * 10) / 10, t: Math.round(r.top * 10) / 10, r: Math.round(r.right * 10) / 10, b: Math.round(r.bottom * 10) / 10, w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10 }; };
      const txt = el => el ? (el.textContent || '').replace(/\\s+/g, ' ').trim() : '';
      const ov = q('#reviewOverlay'), panel = q('#reviewPanel'), btn = q('#reviewOpenBtn'), badge = q('#reviewDueBadge'), side = q('#historySidebar'), nc = q('#sidebarNewChat');
      const st = (window.ZivoReview && ZivoReview.state) ? ZivoReview.state() : null; const cur = st && st.current;
      return {
        overlayHidden: ov ? ov.hidden : null, overlayRect: rr(ov), overlayPos: ov ? getComputedStyle(ov).position : null, overlayZ: ov ? getComputedStyle(ov).zIndex : null,
        panelRect: rr(panel), panelRole: panel ? panel.getAttribute('role') : null, panelModal: panel ? panel.getAttribute('aria-modal') : null, panelLabelledby: panel ? panel.getAttribute('aria-labelledby') : null,
        titleText: txt(q('#reviewTitle')),
        tabReviewSel: q('#reviewTabReview') ? q('#reviewTabReview').getAttribute('aria-selected') : null, tabMapSel: q('#reviewTabMap') ? q('#reviewTabMap').getAttribute('aria-selected') : null,
        tabReviewRole: q('#reviewTabReview') ? q('#reviewTabReview').getAttribute('role') : null, tabMapRole: q('#reviewTabMap') ? q('#reviewTabMap').getAttribute('role') : null,
        bodyClass: document.body.classList.contains('review-open'), bodyOverflow: getComputedStyle(document.body).overflowY, bodyPage: document.body.dataset.page || '',
        activeId: document.activeElement ? (document.activeElement.id || document.activeElement.tagName) : '', activeInPanel: !!(panel && document.activeElement && panel.contains(document.activeElement)),
        expanded: btn ? btn.getAttribute('aria-expanded') : null, btnLabel: btn ? btn.getAttribute('aria-label') : null, btnTitle: btn ? btn.title : null, btnHasDue: btn ? btn.classList.contains('has-due') : null,
        badgeHidden: badge ? badge.hidden : null, badgeText: badge ? badge.textContent : null, btnRect: rr(btn), ncRect: rr(nc), sideRect: rr(side), sideTransform: side ? getComputedStyle(side).transform : null,
        counts: txt(q('#reviewCounts')), vw: innerWidth, vh: innerHeight, sw: document.documentElement.scrollWidth, theme: document.documentElement.getAttribute('data-theme') || '',
        open: !!(window.ZivoReview && ZivoReview.isOpen()), activePageLink: (q('.side-nav-item.is-active') || { dataset: {} }).dataset.pageLink || '',
        st: st ? { tab: st.tab, loading: st.loading, error: st.error, mode: st.mode, items: st.items, index: st.index, finished: st.finished, revealed: st.revealed, summary: st.summary || null, hasMastery: !!st.mastery, masteryLoading: !!st.masteryLoading, masteryError: st.masteryError || '' } : null,
        result: (st && st.result) ? { correct: st.result.correct, correct_answer: st.result.correct_answer, selected: st.result.selected, grade: st.result.grade } : null,
        current: cur ? { id: cur.id, kind: cur.kind, topic: cur.topic, prompt: cur.prompt, options: cur.options || null, answer_text: cur.answer_text || null, hasAnswerKey: ('answer' in cur) || ('explanation' in cur), keys: Object.keys(cur) } : null,
        progress: txt(q('#reviewBody .review-progress-row .review-progress-label')), pill: txt(q('#reviewBody .review-progress-row .review-pill')), topicPill: txt(q('#reviewBody .review-progress-row .review-topic-pill')),
        card: !!q('#reviewBody .review-card'), question: txt(q('#reviewBody .review-question')),
        options: qa('#reviewBody .review-option').map(b => ({ opt: b.dataset.option, cls: b.className, disabled: b.disabled, text: txt(b.querySelector('.review-option-text')), letter: txt(b.querySelector('.review-option-letter')), mark: txt(b.querySelector('.review-option-mark')), aria: b.getAttribute('aria-label') || '' })),
        feedback: q('#reviewBody .review-feedback') ? { cls: q('#reviewBody .review-feedback').className, text: txt(q('#reviewBody .review-feedback')) } : null,
        nextBtn: q('#reviewNextBtn') ? { text: txt(q('#reviewNextBtn')), rect: rr(q('#reviewNextBtn')) } : null,
        fc: q('#reviewBody .review-fc-card') ? { cls: q('#reviewBody .review-fc-card').className, expanded: q('#reviewBody .review-fc-card').getAttribute('aria-expanded'), side: txt(q('#reviewBody .review-fc-side')), text: txt(q('#reviewBody .review-fc-text')), hint: txt(q('#reviewBody .review-fc-hint')) } : null,
        fcShow: !!q('#reviewFcShow'), fcShowRect: rr(q('#reviewFcShow')),
        grades: qa('#reviewBody .review-grade-btn').map(b => ({ grade: b.dataset.grade, cls: b.className, text: txt(b), label: txt(b.querySelector('span')), sub: txt(b.querySelector('small')), disabled: b.disabled, rect: rr(b) })),
        complete: q('#reviewBody .review-complete') ? { title: txt(q('#reviewBody .review-complete b')), text: txt(q('#reviewBody .review-complete p')), buttons: qa('#reviewBody .review-complete .page-actions button').map(b => ({ text: txt(b), id: b.id })) } : null,
        empty: q('#reviewBody .review-empty') ? { title: txt(q('#reviewBody .review-empty b')), text: txt(q('#reviewBody .review-empty p')), buttons: qa('#reviewBody .review-empty .page-actions button').map(b => ({ text: txt(b), id: b.id })) } : null,
      };
    })()`);
    const mapSnap = () => ev(`(() => {
      const q = s => document.querySelector(s), qa = s => Array.from(document.querySelectorAll(s));
      const txt = el => el ? (el.textContent || '').replace(/\\s+/g, ' ').trim() : '';
      const rr = el => { if (!el) return null; const r = el.getBoundingClientRect(); return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) }; };
      const st = ZivoReview.state();
      return {
        tab: st.tab, tabReviewSel: q('#reviewTabReview').getAttribute('aria-selected'), tabMapSel: q('#reviewTabMap').getAttribute('aria-selected'), masteryLoading: st.masteryLoading, masteryError: st.masteryError,
        stats: qa('#reviewBody .pg-stat').map(s => ({ label: txt(s.querySelector('.pg-stat-label')), value: txt(s.querySelector('.pg-stat-value')), sub: txt(s.querySelector('.pg-stat-sub')), feature: s.classList.contains('is-feature') })),
        topics: qa('#reviewTopicList .review-topic-row').map(row => ({
          topic: row.dataset.topic, name: txt(row.querySelector('.review-topic-name')), meta: txt(row.querySelector('.review-topic-meta')),
          sideText: Array.from(row.querySelector('.review-topic-side').children).map(txt),
          barRole: (row.querySelector('.review-bar') || { getAttribute() { return null; } }).getAttribute('role'), barAria: (row.querySelector('.review-bar') || { getAttribute() { return null; } }).getAttribute('aria-label'),
          barSegs: Array.from(row.querySelectorAll('.review-bar span')).map(s => ({ cls: s.className, width: s.style.width, color: getComputedStyle(s).backgroundColor })),
          rowRect: rr(row), barRect: rr(row.querySelector('.review-bar')), mainRect: rr(row.querySelector('.review-topic-main')), sideRect: rr(row.querySelector('.review-topic-side')),
          barColStart: getComputedStyle(row.querySelector('.review-bar')).gridColumnStart, barColEnd: getComputedStyle(row.querySelector('.review-bar')).gridColumnEnd,
          cols: getComputedStyle(row).gridTemplateColumns.split(' ').length
        })),
        recent: qa('#reviewRecentList .review-recent-row').map(r => ({ pill: txt(r.querySelector('.review-result-pill')), pillCls: (r.querySelector('.review-result-pill') || { className: '' }).className, prompt: txt(r.querySelector('.review-recent-prompt')), metas: Array.from(r.querySelectorAll('.review-recent-meta')).map(txt) })),
        imgCount: qa('#reviewBody img, #reviewBody script, #reviewBody svg').length,
      };
    })()`);
    const deckSnap = () => ev(`(() => {
      const fc = document.querySelector('#thread .lb-fc-card-wrap'); if (!fc) return null;
      const txt = el => el ? (el.textContent || '').replace(/\\s+/g, ' ').trim() : '';
      const q = s => fc.querySelector(s); const badge = document.querySelector('#reviewDueBadge');
      return { count: txt(q('.lb-fc-count')), side: txt(q('.lb-fc-side')), text: txt(q('.lb-fc-text')), hint: txt(q('.lb-fc-hint')),
        isBack: q('.lb-fc-card').classList.contains('is-back'), flipHidden: q('.lb-fc-card').hidden, showHidden: q('.lb-fc-show').hidden, againHidden: q('.lb-fc-again').hidden, gotHidden: q('.lb-fc-got').hidden, doneHidden: q('.lb-fc-done').hidden,
        doneText: txt(q('.lb-fc-done-text')), reviewHidden: q('.lb-fc-review').hidden, badgeHidden: badge.hidden, badgeText: badge.textContent };
    })()`);

    const FLAT_FN = `(sels => {
      const bad = []; const seen = new Set();
      const checkEl = (el, pseudo) => {
        const cs = getComputedStyle(el, pseudo || null);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        if (pseudo && (cs.content === 'none' || cs.content === 'normal')) return;
        const tag = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).slice(0, 3).join('.') : '');
        const where = (pseudo ? tag + pseudo : tag).slice(0, 90); const rec = {};
        if (cs.backgroundImage && cs.backgroundImage !== 'none') rec.backgroundImage = cs.backgroundImage.slice(0, 90);
        if (cs.boxShadow && cs.boxShadow !== 'none') rec.boxShadow = cs.boxShadow.slice(0, 90);
        if (cs.textShadow && cs.textShadow !== 'none') rec.textShadow = cs.textShadow.slice(0, 80);
        if (cs.filter && cs.filter !== 'none') rec.filter = cs.filter.slice(0, 80);
        if (cs.backdropFilter && cs.backdropFilter !== 'none') rec.backdropFilter = cs.backdropFilter.slice(0, 80);
        if (cs.maskImage && cs.maskImage !== 'none') rec.maskImage = cs.maskImage.slice(0, 80);
        if (Object.keys(rec).length) bad.push(Object.assign({ where }, rec));
      };
      sels.map(s => document.querySelector(s)).filter(Boolean).forEach(root => {
        [root, ...root.querySelectorAll('*')].forEach(el => { if (seen.has(el)) return; seen.add(el); checkEl(el); checkEl(el, '::before'); checkEl(el, '::after'); });
      });
      return bad;
    })`;
    const flatAudit = sels => ev(`(${FLAT_FN})(${JSON.stringify(sels)})`);
    const flatBad = [];
    const flatCheck = async (label, sels) => { const bad = await flatAudit(sels); if (bad.length) flatBad.push({ label, count: bad.length, bad: bad.slice(0, 4) }); return bad; };
    const materialSnap = () => ev(`(() => {
      const sels = ['#reviewOverlay', '#reviewPanel', '#reviewOpenBtn', '#reviewDueBadge', '.review-tab.is-active', '.review-close', '.review-body', '.review-card', '.review-question', '.review-option', '.review-feedback', '.review-fc-card', '.review-grade-btn', '.pg-btn.is-primary', '.review-pill', '.review-topic-row', '.review-topic-row .review-bar', '.review-bar span', '.review-recent-row', '.pg-stat', '.review-complete', '.review-empty'];
      const root = document.getElementById('reviewOverlay');
      const out = {};
      sels.forEach(s => {
        const outside = (s === '#reviewOverlay' || s === '#reviewOpenBtn' || s === '#reviewDueBadge');
        const el = outside ? document.querySelector(s) : ((root && root.querySelector(s)) || null);
        if (!el) return; const c = getComputedStyle(el); const r = el.getBoundingClientRect();
        out[s] = { bg: c.backgroundColor, img: c.backgroundImage, shadow: c.boxShadow, filter: c.filter, bf: c.backdropFilter, ts: c.textShadow, w: Math.round(r.width), h: Math.round(r.height) };
      });
      return out;
    })()`);
    const matFlat = m => Object.keys(m).every(k => m[k].img === 'none' && m[k].shadow === 'none' && m[k].filter === 'none' && m[k].bf === 'none' && m[k].ts === 'none');

    // ── 1. Boot: clean load, sidebar Review button + badge ────────────────
    await send('Page.enable'); await send('Runtime.enable');
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await viewport(1440, 900, false, 2);
    await send('Page.navigate', { url: APP + '/?qa=review0' }); await waitReady();
    const seedCount0 = db({ cmd: 'items' }).items.filter(i => i.source_session_id.startsWith('qa-review-')).length;
    // Fresh inline deck behaves as before (0 known) - checked on alpha chat before any grading
    await load('chat=' + ALPHA, { theme: 'light' });
    const freshDeckReady = await waitFor("!!document.querySelector('#thread .lb-fc-card-wrap') && !!document.querySelector('#thread .quiz')", 7000);
    const freshDeck = await deckSnap();
    const freshQuiz = await ev("(() => { const q = document.querySelector('#thread .quiz'); return q ? { question: (q.querySelector('.quiz-question') || {}).textContent || '', options: Array.from(q.querySelectorAll('.quiz-option')).map(b => (b.querySelector('.quiz-option-text') || {}).textContent || '') } : null; })()");
    check('fresh inline chat deck hydrates before any grading as "0 of 3 known" starting on card 0, with the quick check rendered',
      freshDeckReady && freshDeck && freshDeck.count === '0 of 3 known' && freshDeck.side === 'Question' && freshDeck.text === FC_A.cards[0].front && freshDeck.isBack === false && freshDeck.showHidden === false && freshDeck.againHidden === true && freshDeck.gotHidden === true && freshDeck.doneHidden === true && !!freshQuiz && freshQuiz.question === QUIZ_A.question && freshQuiz.options.join('|') === QUIZ_A.options.join('|'),
      J({ ready: freshDeckReady, deck: freshDeck, quiz: freshQuiz }));
    check('no page exceptions or console errors on initial loads', errors.length === 0 && consoleErrors.length === 0, J(errors.concat(consoleErrors).slice(0, 3)));

    parkForeign();
    await load('', { theme: 'light' });
    const sPre = await getSummary();
    const badgeReady = await waitFor("(() => { const b = document.getElementById('reviewDueBadge'); return b && !b.hidden && b.textContent === " + JSON.stringify(String(sPre.due_now)) + "; })()", 5000);
    const ph = await overlaySnap();
    const expectStrong = sPre.mastered + sPre.familiar;
    check('sidebar Review button sits beside New chat and the badge shows the server due count (' + sPre.due_now + ')',
      badgeReady && ph.overlayHidden === true && ph.open === false && ph.btnRect && ph.ncRect && ph.btnRect.w >= 40 && ph.btnRect.h >= 36 && Math.abs(ph.btnRect.t - ph.ncRect.t) <= 6 && ph.btnRect.l >= ph.ncRect.r - 1 && (ph.btnRect.l - ph.ncRect.r) <= 16 &&
      ph.sideRect.w > 200 && ph.sideRect.l >= -1 && ph.sideTransform === 'none' && ph.badgeHidden === false && ph.badgeText === String(sPre.due_now) && ph.btnHasDue === true && ph.btnLabel === ('Open review room: ' + sPre.due_now + ' due') && ph.btnTitle === (sPre.due_now + ' due for review') && sPre.due_now === seedCount0 && seedCount0 === 7,
      J({ due: sPre.due_now, seedCount0, badge: ph.badgeText, badgeHidden: ph.badgeHidden, btn: ph.btnRect, nc: ph.ncRect, side: ph.sideRect, transform: ph.sideTransform, aria: ph.btnLabel }));
    await shot('01-home-light-1440');

    // ── 2. Open overlay via button: a11y, focus, body lock, geometry ──────
    parkForeign();
    await clickSel('#reviewOpenBtn');
    const opened = await waitFor("(() => { const s = window.ZivoReview && ZivoReview.state(); return s && s.open && !s.loading && s.items === 7 && !!document.querySelector('#reviewBody .review-card'); })()", 6000);
    const s1 = await overlaySnap();
    const openOk = opened && s1.overlayHidden === false && s1.open === true && s1.expanded === 'true' && s1.panelRole === 'dialog' && s1.panelModal === 'true' && s1.panelLabelledby === 'reviewTitle' && s1.titleText === 'Review room' &&
      s1.activeId === 'reviewClose' && s1.activeInPanel === true && s1.bodyClass === true && s1.bodyOverflow === 'hidden' && s1.overlayPos === 'fixed' && s1.overlayRect.l === 0 && s1.overlayRect.t === 0 && Math.abs(s1.overlayRect.w - 1440) < 1 && Math.abs(s1.overlayRect.h - 900) < 1 &&
      s1.panelRect.l >= 0 && s1.panelRect.t >= 0 && s1.panelRect.r <= 1440 && s1.panelRect.b <= 900 && s1.tabReviewRole === 'tab' && s1.tabMapRole === 'tab' && s1.tabReviewSel === 'true' && s1.tabMapSel === 'false';
    check('clicking Review opens a labelled aria-modal dialog, focuses the close button, locks body scroll, overlay covers the viewport and the panel fits inside it',
      openOk, J({ opened, hidden: s1.overlayHidden, modal: s1.panelModal, labelledby: s1.panelLabelledby, title: s1.titleText, active: s1.activeId, bodyClass: s1.bodyClass, overflow: s1.bodyOverflow, ov: s1.overlayRect, panel: s1.panelRect, pos: s1.overlayPos, tabs: [s1.tabReviewRole, s1.tabMapRole, s1.tabReviewSel, s1.tabMapSel] }));
    const sPost = await getSummary();
    const expCounts = sPost.due_now + ' due · ' + (sPost.mastered + sPost.familiar) + ' strong · ' + sPost.total_items + ' saved';
    check('overlay counts text matches the server summary and the active Review tab is selected',
      s1.counts === expCounts && s1.tabReviewSel === 'true' && s1.tabMapSel === 'false' && sPost.due_now === 7, J({ counts: s1.counts, expCounts, due: sPost.due_now, total: sPost.total_items }));

    // Flat computed styles (light) in the room
    await flatCheck('room-quiz-light', ['#reviewOverlay', '#reviewOpenBtn']);
    const matRoom = await materialSnap();
    for (const k of ['#reviewPanel', '.review-card', '.review-option', '.review-close', '.review-tab.is-active', '.review-pill', '#reviewOpenBtn']) {
      if (!matRoom[k] || !matFlat({ [k]: matRoom[k] }) || matRoom[k].w < 1) flatBad.push({ label: 'material-room-light', key: k, rec: matRoom[k] || 'missing' });
    }
    const savedRes = sPost;

    // ── 3. First queue item + interleaving + payload hiding ───────────────
    const firstOk = s1.progress === 'Item 1 of 7' && s1.pill === 'Quick check' && s1.topicPill === TOPIC_A && s1.question === QUIZ_A.question && s1.options.length === 4 && s1.options.map(o => o.text).join('|') === QUIZ_A.options.join('|') &&
      s1.options.every(o => !o.disabled && !/is-(correct|wrong|muted)/.test(o.cls)) && s1.options.map(o => o.letter).join('') === 'ABCD' && !s1.feedback && !s1.nextBtn && s1.fc === null && s1.current && s1.current.id === alphaQuizId && s1.current.kind === 'quiz' && s1.current.topic === TOPIC_A && s1.current.hasAnswerKey === false && s1.complete === null && s1.empty === null;
    check('first queue item shows "Item 1 of 7", Quick check pill, alpha topic, the question and 4 enabled options A-D with no feedback yet',
      firstOk, J({ progress: s1.progress, pill: s1.pill, topic: s1.topicPill, q: s1.question, opts: s1.options.map(o => o.text + '/' + o.letter + '/' + o.cls), cur: s1.current && { id: s1.current.id, kind: s1.current.kind, hasKey: s1.current.hasAnswerKey } }));

    const qDue = await apiGet('/api/review?mode=due&limit=50');
    const dueItems = qDue.body.items || [];
    const topicsSeq = dueItems.map(i => i.topic);
    const kindsSeq = dueItems.map(i => i.kind === 'quiz' ? 'q' : 'f');
    const altOk = topicsSeq.join('|') === [TOPIC_A, TOPIC_B, TOPIC_A, TOPIC_B, TOPIC_A, TOPIC_B, TOPIC_A].join('|') && kindsSeq.join('') === 'qqfffff' &&
      dueItems.map(i => i.id).join(',') === [alphaQuizId, betaQuizId, ...alphaCardIds.slice(0, 1), ...betaCardIds.slice(0, 1), alphaCardIds[1], betaCardIds[1], alphaCardIds[2]].join(',');
    const spoilerKeys = ['answer', 'explanation', 'answer_text'];
    const quizLeak = dueItems.filter(i => i.kind === 'quiz').some(i => spoilerKeys.some(k => k in i) || JSON.stringify(i).indexOf('Multiplying numerator') !== -1 || JSON.stringify(i).indexOf('thylakoid membranes of the chloroplast') !== -1);
    const fcLeakOnQuiz = dueItems.some(i => i.kind === 'quiz' && 'answer_text' in i);
    check('mixed queue interleaves alpha/beta topics (quiz, quiz, then alternating flashcards) and the due payload hides quiz answers server-side',
      qDue.status === 200 && dueItems.length === 7 && altOk && !quizLeak && !fcLeakOnQuiz && dueItems.filter(i => i.kind === 'quiz').every(i => i.options && i.options.length === 4) && dueItems.filter(i => i.kind === 'flashcard').every(i => typeof i.answer_text === 'string' && i.answer_text.length > 0),
      J({ n: dueItems.length, topics: topicsSeq, kinds: kindsSeq, ids: dueItems.map(i => i.id), leak: quizLeak }));
    await shot('02-review-room-quiz-light');

    // ── 4. Wrong quiz answer ──────────────────────────────────────────────
    parkForeign();
    const attemptsBefore = db({ cmd: 'items', session: ALPHA }).items.find(i => i.id === alphaQuizId);
    const priorAttAlpha = db({ cmd: 'attempts', session: ALPHA }).attempts.length;
    await clickSel('#reviewBody .review-option[data-option="0"]');
    const wrongReady = await waitFor("!!document.querySelector('#reviewBody .review-feedback.is-wrong') && !!document.getElementById('reviewNextBtn') && document.querySelectorAll('#reviewBody .review-option').length === 4", 6000);
    const s2 = await overlaySnap();
    const attAlpha = db({ cmd: 'attempts', session: ALPHA }).attempts;
    const alphaAfterWrong = db({ cmd: 'items', session: ALPHA }).items.find(i => i.id === alphaQuizId);
    const sumAfterWrong = await getSummary();
    const wrongFb = norm('Not quite. The correct answer is B. ' + QUIZ_A.explanation);
    const o = s2.options || [];
    const wrongUiOk = wrongReady && o[0] && o[0].cls.includes('is-wrong') && o[0].disabled && o[0].mark === '✕' && o[1] && o[1].cls.includes('is-correct') && o[1].disabled && o[1].mark === '✓' && o[2] && o[2].cls.includes('is-muted') && o[2].disabled && o[3] && o[3].cls.includes('is-muted') && o[3].disabled &&
      s2.feedback && s2.feedback.cls.includes('is-wrong') && s2.feedback.text === wrongFb && s2.nextBtn && s2.nextBtn.text === 'Next item' && s2.result && s2.result.correct === false && s2.result.correct_answer === 1 && s2.result.selected === 0 && s2.result.grade === 'again';
    check('wrong quiz pick: chosen option gets is-wrong, key gets is-correct, others muted, wrong feedback + explanation, "Next item" shown',
      !!wrongUiOk, J({ ready: wrongReady, opts: o.map(x => ({ t: x.text, c: x.cls, m: x.mark, d: x.disabled })), fb: s2.feedback, next: s2.nextBtn && s2.nextBtn.text, result: s2.result }));
    const gapWrong = alphaAfterWrong ? (Date.parse(alphaAfterWrong.due_at) - Date.parse(alphaAfterWrong.last_reviewed_at)) / 1000 : NaN;
    const newAtt = attAlpha[attAlpha.length - 1];
    const wrongDbOk = alphaAfterWrong.last_grade === 'again' && alphaAfterWrong.reps === 1 && alphaAfterWrong.lapses === 1 && alphaAfterWrong.last_result === 0 && alphaAfterWrong.interval_days === 0 && alphaAfterWrong.due === false && Math.abs(gapWrong - 600) <= 2 &&
      attAlpha.length === priorAttAlpha + 1 && newAtt.item_id === alphaQuizId && newAtt.item_kind === 'quiz' && newAtt.selected === 0 && newAtt.is_correct === false && newAtt.grade === 'again' && newAtt.session_id === ALPHA;
    const expWrongCounts = sumAfterWrong.due_now + ' due · ' + (sumAfterWrong.mastered + sumAfterWrong.familiar) + ' strong · ' + sumAfterWrong.total_items + ' saved';
    check('wrong pick logs a review_attempts row, reschedules the item ~10 min out (reps 1, lapses 1) and drops badge/counts to ' + sumAfterWrong.due_now,
      wrongDbOk && sumAfterWrong.due_now === 6 && s2.badgeText === '6' && s2.badgeHidden === false && s2.btnLabel === 'Open review room: 6 due' && s2.counts === expWrongCounts,
      J({ item: { g: alphaAfterWrong.last_grade, reps: alphaAfterWrong.reps, lapses: alphaAfterWrong.lapses, int: alphaAfterWrong.interval_days, due: alphaAfterWrong.due, gap: gapWrong }, att: newAtt && { id: newAtt.id, sel: newAtt.selected, ok: newAtt.is_correct, g: newAtt.grade, kind: newAtt.item_kind }, dueNow: sumAfterWrong.due_now, badge: s2.badgeText, counts: s2.counts, exp: expWrongCounts }));
    await flatCheck('room-quiz-feedback-light', ['#reviewOverlay', '#reviewOpenBtn']);
    await shot('03-review-quiz-wrong-light');

    await clickSel('#reviewNextBtn');
    const nextOk = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 1 && document.querySelectorAll('#reviewBody .review-option').length === 4 && !document.querySelector('#reviewBody .review-feedback') && !document.getElementById('reviewNextBtn'); })()", 5000);
    const s3 = await overlaySnap();
    check('Next advances to "Item 2 of 7": beta quiz with fresh enabled options and no leftover feedback',
      nextOk && s3.progress === 'Item 2 of 7' && s3.pill === 'Quick check' && s3.topicPill === TOPIC_B && s3.question === QUIZ_B.question && s3.options.map(x => x.text).join('|') === QUIZ_B.options.join('|') && s3.options.every(x => !x.disabled && !/is-(correct|wrong|muted)/.test(x.cls)) && !s3.feedback && !s3.nextBtn && s3.current.id === betaQuizId && s3.current.topic === TOPIC_B,
      J({ index: s3.st && s3.st.index, progress: s3.progress, topic: s3.topicPill, q: s3.question, cur: s3.current && { id: s3.current.id, topic: s3.current.topic } }));

    // ── 5. Correct quiz answer ────────────────────────────────────────────
    parkForeign();
    await clickSel('#reviewBody .review-option[data-option="2"]');
    const rightReady = await waitFor("!!document.querySelector('#reviewBody .review-feedback.is-correct') && !!document.getElementById('reviewNextBtn')", 6000);
    const s4 = await overlaySnap();
    const betaQuizAfter = db({ cmd: 'items', session: BETA }).items.find(i => i.id === betaQuizId);
    const attBeta = db({ cmd: 'attempts', session: BETA }).attempts;
    const sumAfterRight = await getSummary();
    const gapRight = betaQuizAfter ? (Date.parse(betaQuizAfter.due_at) - Date.parse(betaQuizAfter.last_reviewed_at)) / 1000 : NaN;
    const rOpts = s4.options || [];
    const expRightFb = norm('Correct. ' + QUIZ_B.explanation);
    const rightAtt = attBeta[attBeta.length - 1];
    const expRightCounts = sumAfterRight.due_now + ' due · ' + (sumAfterRight.mastered + sumAfterRight.familiar) + ' strong · ' + sumAfterRight.total_items + ' saved';
    check('correct quiz pick: is-correct + "Correct." feedback, DB logs good / 1-day interval, badge and counts drop to ' + sumAfterRight.due_now,
      rightReady && s4.feedback.cls.includes('is-correct') && s4.feedback.text === expRightFb && rOpts[2].cls.includes('is-correct') && rOpts.filter(x => x.cls.includes('is-wrong')).length === 0 && s4.nextBtn.text === 'Next item' && s4.result && s4.result.correct === true && s4.result.correct_answer === 2 && s4.result.grade === 'good' &&
      betaQuizAfter.last_grade === 'good' && betaQuizAfter.reps === 1 && betaQuizAfter.lapses === 0 && betaQuizAfter.last_result === 1 && betaQuizAfter.interval_days === 1 && betaQuizAfter.due === false && Math.abs(gapRight - 86400) <= 2 &&
      attBeta.length === 1 && rightAtt.item_id === betaQuizId && rightAtt.selected === 2 && rightAtt.is_correct === true && rightAtt.grade === 'good' && rightAtt.item_kind === 'quiz' &&
      sumAfterRight.due_now === 5 && s4.badgeText === '5' && s4.counts === expRightCounts,
      J({ ready: rightReady, fb: s4.feedback, res: s4.result, item: { g: betaQuizAfter && betaQuizAfter.last_grade, reps: betaQuizAfter && betaQuizAfter.reps, int: betaQuizAfter && betaQuizAfter.interval_days, gap: gapRight }, att: rightAtt, dueNow: sumAfterRight.due_now, badge: s4.badgeText, counts: s4.counts }));

    await clickSel('#reviewNextBtn');
    const item3Ok = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 2 && !!document.querySelector('#reviewBody .review-fc-card'); })()", 5000);
    const s5 = await overlaySnap();
    check('Next advances to "Item 3 of 7": alpha flashcard face-down with "Show answer", no grade buttons exposed before reveal',
      item3Ok && s5.progress === 'Item 3 of 7' && s5.pill === 'Flashcard' && s5.topicPill === TOPIC_A && s5.fc && s5.fc.cls === 'review-fc-card' && s5.fc.expanded === 'false' && s5.fc.side === 'Question' && s5.fc.text === FC_A.cards[0].front && s5.fc.hint === 'Tap to reveal the answer' && s5.fcShow === true && s5.grades.length === 0 && s5.current.id === alphaCardIds[0],
      J({ progress: s5.progress, pill: s5.pill, topic: s5.topicPill, fc: s5.fc, fcShow: s5.fcShow, grades: s5.grades.length }));

    // ── 6. Flashcards in the review room ──────────────────────────────────
    parkForeign();
    await clickSel('#reviewFcShow');
    const revealOk = await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 4000);
    const s6 = await overlaySnap();
    const gradeSeq = s6.grades.map(g => g.grade).join(',');
    const gradeTexts = s6.grades.map(g => g.label + '|' + g.sub).join(',');
    check('Show answer reveals the back of the card and exactly 4 grade buttons (again, hard, good, easy) with their labels',
      revealOk && s6.fc.cls.includes('is-back') && s6.fc.expanded === 'true' && s6.fc.side === 'Answer' && s6.fc.text === FC_A.cards[0].back && s6.fc.hint === 'How well did you remember it?' && s6.fcShow === false &&
      gradeSeq === 'again,hard,good,easy' && gradeTexts === 'Again|Missed,Hard|Tricky,Good|Got it,Easy|Effortless' &&
      s6.grades.every((g, i) => g.cls.includes(['is-again', 'is-hard', 'is-good', 'is-easy'][i]) && g.disabled === false),
      J({ revealOk, fc: s6.fc, grades: s6.grades.map(g => ({ g: g.grade, c: g.cls, t: g.label + '/' + g.sub, d: g.disabled })) }));
    await flatCheck('room-flashcard-revealed-light', ['#reviewOverlay', '#reviewOpenBtn']);
    await shot('04-review-flashcard-revealed-light');

    await clickSel('#reviewBody .review-grade-btn[data-grade="good"]');
    const advGoodOk = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 3 && !!document.querySelector('#reviewBody .review-fc-card'); })()", 6000);
    const s7 = await overlaySnap();
    const alphaCardsAfterGood = db({ cmd: 'items', session: ALPHA }).items;
    const aCard0 = alphaCardsAfterGood.find(i => i.id === alphaCardIds[0]);
    const attAfterGood = db({ cmd: 'attempts', item_id: alphaCardIds[0] }).attempts;
    const sumAfterGood = await getSummary();
    const gapGood = aCard0 ? (Date.parse(aCard0.due_at) - Date.parse(aCard0.last_reviewed_at)) / 1000 : NaN;
    check('Good on alpha card 0 advances to "Item 4 of 7" (beta card 0) and DB logs last_grade good, reps 1, 1-day interval, flashcard attempt',
      advGoodOk && s7.progress === 'Item 4 of 7' && s7.pill === 'Flashcard' && s7.topicPill === TOPIC_B && s7.fc && s7.fc.text === FC_B.cards[0].front && s7.fc.cls === 'review-fc-card' && s7.current.id === betaCardIds[0] &&
      aCard0.last_grade === 'good' && aCard0.reps === 1 && aCard0.lapses === 0 && aCard0.last_result === 1 && aCard0.interval_days === 1 && aCard0.due === false && Math.abs(gapGood - 86400) <= 2 &&
      attAfterGood.length === 1 && attAfterGood[0].item_kind === 'flashcard' && attAfterGood[0].grade === 'good' && attAfterGood[0].is_correct === true && attAfterGood[0].selected === null && sumAfterGood.due_now === 4,
      J({ advGoodOk, progress: s7.progress, topic: s7.topicPill, text: s7.fc && s7.fc.text, item: { g: aCard0 && aCard0.last_grade, reps: aCard0 && aCard0.reps, int: aCard0 && aCard0.interval_days, gap: gapGood }, att: attAfterGood[0] && { k: attAfterGood[0].item_kind, g: attAfterGood[0].grade, ok: attAfterGood[0].is_correct }, dueNow: sumAfterGood.due_now }));

    // Item 4 (beta card 0): reveal by clicking the card itself, grade good
    await clickSel('#reviewBody .review-fc-card');
    const revealClickOk = await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4 && document.querySelector('#reviewBody .review-fc-card').classList.contains('is-back')", 4000);
    const s7b = await overlaySnap();
    await clickSel('#reviewBody .review-grade-btn[data-grade="good"]');
    const advGood2Ok = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 4 && !!document.querySelector('#reviewBody .review-fc-card'); })()", 6000);
    const s8 = await overlaySnap();
    const bCard0 = db({ cmd: 'items', session: BETA }).items.find(i => i.id === betaCardIds[0]);
    check('tapping the flashcard itself flips it to the answer; Good on beta card 0 advances to "Item 5 of 7" (alpha card 1) and logs good',
      revealClickOk && s7b.fc.cls.includes('is-back') && s7b.fc.text === FC_B.cards[0].back && s7b.fc.side === 'Answer' &&
      advGood2Ok && s8.progress === 'Item 5 of 7' && s8.topicPill === TOPIC_A && s8.fc && s8.fc.text === FC_A.cards[1].front && s8.fc.cls === 'review-fc-card' &&
      bCard0.last_grade === 'good' && bCard0.reps === 1 && bCard0.lapses === 0 && bCard0.interval_days === 1 && bCard0.due === false,
      J({ revealClickOk, flip: s7b.fc, advGood2Ok, progress: s8.progress, topic: s8.topicPill, text: s8.fc && s8.fc.text, item: { g: bCard0.last_grade, reps: bCard0.reps, int: bCard0.interval_days } }));

    // Item 5 (alpha card 1): reveal via Show answer, grade again
    parkForeign();
    await clickSel('#reviewFcShow');
    await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 4000);
    await clickSel('#reviewBody .review-grade-btn[data-grade="again"]');
    const advAgainOk = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 5 && !!document.querySelector('#reviewBody .review-fc-card') && !document.querySelector('#reviewBody .review-grade-btn'); })()", 6000);
    const s9 = await overlaySnap();
    const aCard1 = db({ cmd: 'items', session: ALPHA }).items.find(i => i.id === alphaCardIds[1]);
    const attAgain = db({ cmd: 'attempts', item_id: alphaCardIds[1] }).attempts;
    const sumAfterAgain = await getSummary();
    const gapAgain = aCard1 ? (Date.parse(aCard1.due_at) - Date.parse(aCard1.last_reviewed_at)) / 1000 : NaN;
    const expAgainCounts = sumAfterAgain.due_now + ' due · ' + (sumAfterAgain.mastered + sumAfterAgain.familiar) + ' strong · ' + sumAfterAgain.total_items + ' saved';
    check('Again on alpha card 1 logs grade again with 1 lapse, reschedules ~10 min out, advances to "Item 6 of 7" (beta card 1) and drops the badge to ' + sumAfterAgain.due_now,
      advAgainOk && s9.progress === 'Item 6 of 7' && s9.topicPill === TOPIC_B && s9.fc && s9.fc.text === FC_B.cards[1].front && s9.fc.cls === 'review-fc-card' &&
      aCard1.last_grade === 'again' && aCard1.reps === 1 && aCard1.lapses === 1 && aCard1.streak === 0 && aCard1.interval_days === 0 && aCard1.last_result === 0 && aCard1.due === false && Math.abs(gapAgain - 600) <= 2 &&
      attAgain.length === 1 && attAgain[0].grade === 'again' && attAgain[0].is_correct === false && attAgain[0].item_kind === 'flashcard' &&
      sumAfterAgain.due_now === 2 && s9.badgeText === '2' && s9.counts === expAgainCounts,
      J({ advAgainOk, progress: s9.progress, topical: s9.topicPill, text: s9.fc && s9.fc.text, item: { g: aCard1.last_grade, lapses: aCard1.lapses, reps: aCard1.reps, int: aCard1.interval_days, gap: gapAgain, due: aCard1.due }, att: attAgain[0] && { g: attAgain[0].grade, ok: attAgain[0].is_correct }, dueNow: sumAfterAgain.due_now, badge: s9.badgeText, counts: s9.counts, exp: expAgainCounts }));

    // Item 6 (beta card 1): reveal via card tap, grade easy; item 7 (alpha card 2): reveal via Show answer, grade hard -> completion
    await clickSel('#reviewBody .review-fc-card');
    await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 4000);
    await clickSel('#reviewBody .review-grade-btn[data-grade="easy"]');
    const advEasyOk = await waitFor("(() => { const s = ZivoReview.state(); return s.index === 6 && !!document.querySelector('#reviewBody .review-fc-card'); })()", 6000);
    const s10 = await overlaySnap();
    await clickSel('#reviewFcShow');
    await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 4000);
    await clickSel('#reviewBody .review-grade-btn[data-grade="hard"]');
    const completeOk = await waitFor("!!document.querySelector('#reviewBody .review-complete')", 6000);
    const s11 = await overlaySnap();
    const bCard1 = db({ cmd: 'items', session: BETA }).items.find(i => i.id === betaCardIds[1]);
    const aCard2 = db({ cmd: 'items', session: ALPHA }).items.find(i => i.id === alphaCardIds[2]);
    const sumDone = await getSummary();
    const gapEasy = bCard1 ? (Date.parse(bCard1.due_at) - Date.parse(bCard1.last_reviewed_at)) / 1000 : NaN;
    const gapHard = aCard2 ? (Date.parse(aCard2.due_at) - Date.parse(aCard2.last_reviewed_at)) / 1000 : NaN;
    check('Easy (beta card 1 -> 3 days) and Hard (alpha card 2 -> 1 day) reschedule correctly, advance to "Item 7 of 7" and finish the queue',
      advEasyOk && s10.progress === 'Item 7 of 7' && s10.topicPill === TOPIC_A && s10.fc.text === FC_A.cards[2].front &&
      completeOk && bCard1.last_grade === 'easy' && bCard1.reps === 1 && bCard1.lapses === 0 && bCard1.streak === 1 && bCard1.interval_days === 3 && bCard1.due === false && Math.abs(gapEasy - 259200) <= 2 &&
      aCard2.last_grade === 'hard' && aCard2.reps === 1 && aCard2.lapses === 0 && aCard2.streak === 0 && aCard2.interval_days === 1 && aCard2.ease === 2.35 && aCard2.due === false && Math.abs(gapHard - 86400) <= 2 && sumDone.due_now === 0,
      J({ advEasyOk, p7: s10.progress, bCard1: { g: bCard1.last_grade, int: bCard1.interval_days, streak: bCard1.streak, gap: gapEasy }, aCard2: { g: aCard2.last_grade, int: aCard2.interval_days, ease: aCard2.ease, streak: aCard2.streak, gap: gapHard }, dueNow: sumDone.due_now, completeOk }));

    // ── 7. Completion box + Done ──────────────────────────────────────────
    const comp = s11.complete || { title: '', text: '', buttons: [] };
    const expCompText = '7 items reviewed · 5 correct or remembered · 2 to revisit. Every rating updated your learning ledger.';
    const compBtns = comp.buttons.map(b => b.text);
    const doneBtnId = (comp.buttons.find(b => b.text === 'Done') || {}).id;
    const expDoneCounts = sumDone.due_now + ' due · ' + (sumDone.mastered + sumDone.familiar) + ' strong · ' + sumDone.total_items + ' saved';
    check('completion box shows reviewed/correct/revisit counts and Open learning map, Practice all again, Done; badge hides and counts show 0 due',
      comp.title === 'Review complete.' && comp.text === expCompText && compBtns.join('|') === 'Open learning map|Practice all again|Done' && doneBtnId === 'reviewDoneBtn' && s11.st && s11.st.finished === true && s11.st.index === 7 &&
      s11.badgeHidden === true && s11.badgeText === '0' && s11.btnHasDue === false && s11.btnLabel === 'Open review room' && s11.counts === expDoneCounts && sumDone.due_now === 0,
      J({ comp, badgeHidden: s11.badgeHidden, badge: s11.badgeText, counts: s11.counts, expDoneCounts, dueNow: sumDone.due_now }));
    await shot('05-review-complete-light');

    await clickSel('#reviewDoneBtn');
    const closedDone = await waitFor("document.getElementById('reviewOverlay').hidden === true && !document.body.classList.contains('review-open')", 4000);
    await sleep(350); // let refreshReviewBadge settle
    const s12 = await overlaySnap();
    const sumAfterDone = await getSummary();
    check('Done closes the overlay, restores focus to #reviewOpenBtn, clears the body lock/aria-expanded and refreshes the badge (0 due, hidden)',
      closedDone && s12.overlayHidden === true && s12.open === false && s12.bodyClass === false && s12.bodyOverflow !== 'hidden' && s12.expanded === 'false' && s12.activeId === 'reviewOpenBtn' && s12.badgeHidden === true && s12.badgeText === '0' && s12.btnHasDue === false && sumAfterDone.due_now === 0,
      J({ closedDone, hidden: s12.overlayHidden, bodyClass: s12.bodyClass, overflow: s12.bodyOverflow, expanded: s12.expanded, active: s12.activeId, badgeHidden: s12.badgeHidden, badge: s12.badgeText, dueNow: sumAfterDone.due_now }));

    // ── 8. Caught-up state, Practice all, mocked empty-all ────────────────
    parkForeign();
    const sumCaught = await getSummary();
    await clickSel('#reviewOpenBtn');
    const emptyOk = await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    const e1 = await overlaySnap();
    const emp = e1.empty || { title: '', text: '', buttons: [] };
    const empBtns = emp.buttons.map(b => b.text);
    const practiceLabel = 'Practice all ' + sumCaught.total_items + ' items';
    check('caught-up state shows "All caught up.", next review text and Practice all ' + sumCaught.total_items + ' items / Open learning map / Done',
      emptyOk && emp.title === 'All caught up.' && /^No reviews are due right now\. Next review .+\. New quick checks and flashcard decks from your chats appear here automatically\.$/.test(emp.text) && !/undefined|NaN/.test(emp.text) &&
      empBtns.join('|') === [practiceLabel, 'Open learning map', 'Done'].join('|') && e1.st && e1.st.items === 0 && e1.st.mode === 'due' && e1.activeId === 'reviewClose',
      J({ emptyOk, emp, btns: empBtns, dueNow: sumCaught.due_now, total: sumCaught.total_items, next: sumCaught.next_due_at }));
    await shot('06-review-caught-up-light');

    await clickText('#reviewBody .review-empty', 'Done');
    const closedCaught = await waitFor("document.getElementById('reviewOverlay').hidden === true", 4000);
    const s13 = await overlaySnap();
    check('Done in the caught-up state closes the overlay and restores focus to the opener',
      closedCaught && s13.overlayHidden === true && s13.expanded === 'false' && s13.activeId === 'reviewOpenBtn' && s13.bodyClass === false, J({ closedCaught, active: s13.activeId, expanded: s13.expanded }));

    parkForeign();
    await clickSel('#reviewOpenBtn');
    await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    const totalAll = Math.min(50, (await getSummary()).total_items);
    await clickText('#reviewBody .review-empty', practiceLabel);
    const allOk = await waitFor("(() => { const s = ZivoReview.state(); return s.mode === 'all' && !s.loading && s.items === " + totalAll + " && !!document.querySelector('#reviewBody .review-card'); })()", 5000);
    const s14 = await overlaySnap();
    check('Practice all ' + sumCaught.total_items + ' items loads the full ledger into the room (.review-card visible, mode "all", Item 1 of ' + totalAll + ')',
      allOk && s14.st && s14.st.mode === 'all' && s14.st.items === totalAll && s14.card === true && s14.progress === ('Item 1 of ' + totalAll) && !!s14.current && s14.empty === null && s14.complete === null,
      J({ allOk, mode: s14.st && s14.st.mode, items: s14.st && s14.st.items, totalAll, progress: s14.progress, card: s14.card, cur: s14.current && { id: s14.current.id, kind: s14.current.kind } }));
    await shot('07-review-practice-all-light');
    await clickSel('#reviewClose');
    await waitFor("document.getElementById('reviewOverlay').hidden === true", 4000);

    // Mocked empty-all: intercept only /api/review?mode=all
    const EMPTY_SUMMARY = { total_items: 0, due_now: 0, due_reviews: 0, new: 0, learning: 0, familiar: 0, mastered: 0, quiz: { total: 0, due: 0 }, flashcards: { total: 0, due: 0 }, attempts_total: 0, attempts_today: 0, quiz_attempts_7d: 0, quiz_correct_7d: 0, accuracy_7d: null, last_reviewed_at: null, next_due_at: null };
    await ev("(() => { window.__origFetchReview = window.fetch; window.__mockAllCalls = 0; window.fetch = function(url, opts) { const u = String(url); if (u.indexOf('/api/review?mode=all') === 0) { window.__mockAllCalls++; return Promise.resolve(new Response(JSON.stringify({ ok: true, mode: 'all', kind: '', items: [], summary: " + JSON.stringify(EMPTY_SUMMARY) + " }), { status: 200, headers: { 'Content-Type': 'application/json' } })); } return window.__origFetchReview.apply(this, arguments); }; return true; })()");
    parkForeign();
    await clickSel('#reviewOpenBtn');
    await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    await clickText('#reviewBody .review-empty', practiceLabel);
    const nothingOk = await waitFor("(() => { const b = document.querySelector('#reviewBody .review-empty b'); return !!b && b.textContent === 'Nothing to review yet' && ZivoReview.state().mode === 'all'; })()", 5000);
    const e2 = await overlaySnap();
    const emp2 = e2.empty || { title: '', text: '', buttons: [] };
    const calls2 = await ev('window.__mockAllCalls');
    await clickText('#reviewBody .review-empty', 'Done');
    const closedMock = await waitFor("document.getElementById('reviewOverlay').hidden === true", 4000);
    const restored = await ev("(() => { if (window.__origFetchReview) { window.fetch = window.__origFetchReview; delete window.__origFetchReview; } return typeof window.__mockAllCalls === 'number'; })()");
    await ev("ZivoReview.refreshBadge()"); await sleep(300);
    const s15 = await overlaySnap();
    check('empty-all state (mocked /api/review?mode=all): "Nothing to review yet" with Ask for flashcards / Done, Done closes, real fetch restored and badge stays hidden',
      nothingOk && emp2.title === 'Nothing to review yet' && /^Quick checks and flashcard decks from your chats become review items here\./.test(emp2.text) && emp2.buttons.map(b => b.text).join('|') === 'Ask for flashcards|Done' && calls2 === 1 &&
      closedMock && restored && s15.overlayHidden === true && s15.badgeHidden === true && s15.activeId === 'reviewOpenBtn',
      J({ nothingOk, title: emp2.title, text: emp2.text, btns: emp2.buttons.map(b => b.text), calls: calls2, closedMock, restored, active: s15.activeId, badgeHidden: s15.badgeHidden }));

    // ── 9. Learning map ───────────────────────────────────────────────────
    parkForeign();
    const masteryApi = (await apiGet('/api/mastery')).body.mastery;
    const sumMap = await getSummary();
    await clickSel('#reviewOpenBtn');
    await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    await clickSel('#reviewTabMap');
    const mapReady = await waitFor("document.querySelectorAll('#reviewBody .pg-stat').length === 4 && document.querySelectorAll('#reviewTopicList .review-topic-row').length > 0 && !ZivoReview.state().masteryLoading", 6000);
    const m1 = await mapSnap();
    const tot = masteryApi.totals;
    const expAcc = tot.quiz_accuracy == null ? '-' : (String(tot.quiz_accuracy) + '%');
    const stStats = m1.stats.map(s => s.label + '=' + s.value + ' / ' + s.sub);
    const statsDetail = m1.stats.map(s => s.label + '|' + s.value + '|' + s.sub);
    const statsExp = ['Due now|' + 0, 'Strong|' + (tot.mastered + tot.familiar) + '|' + tot.mastered + ' mastered · ' + tot.familiar + ' familiar', 'Quick-check accuracy|' + expAcc + '|' + (tot.quiz_attempts ? (tot.quiz_correct + ' of ' + tot.quiz_attempts + ' attempts') : 'No attempts yet'), 'Saved items|' + tot.total + '|' + tot.quiz + ' quick checks · ' + tot.flashcard + ' flashcards'];
    const stat0Ok = m1.stats[0] && m1.stats[0].label === 'Due now' && m1.stats[0].value === '0' && /^\d+ scheduled · \d+ new$/.test(m1.stats[0].sub) && m1.stats[0].feature === true && sumMap.due_now === 0;
    const statRestOk = statsDetail[1] === statsExp[1] && statsDetail[2] === statsExp[2] && statsDetail[3] === statsExp[3];
    check('Learning map shows 4 stat cards (Due now, Strong, Quick-check accuracy, Saved items) matching /api/mastery',
      mapReady && m1.tab === 'map' && m1.tabMapSel === 'true' && m1.tabReviewSel === 'false' && m1.stats.length === 4 && stat0Ok && statRestOk, J({ mapReady, stats: statsDetail, exp: statsExp, acc: expAcc }));

    const rowA = m1.topics.find(t => t.topic === TOPIC_A);
    const rowB = m1.topics.find(t => t.topic === TOPIC_B);
    const segOk = t => t && t.barRole === 'img' && t.barSegs.length >= 1 && t.barSegs.every(s => /is-(mastered|familiar|learning|new)/.test(s.cls)) && Math.abs(t.barSegs.reduce((a, s) => a + parseFloat(s.width || '0'), 0) - 100) < 0.5;
    const topicsOk = rowA && rowA.name === TOPIC_A && rowA.meta === '1 quick check · 3 flashcards' && rowA.sideText.join('|') === '0 of 4 strong|0 due · 0% checks' && rowA.barAria === '0 mastered, 0 familiar, 4 learning, 0 new' && segOk(rowA) && rowA.barSegs.length === 1 && rowA.barSegs[0].cls === 'is-learning' && parseFloat(rowA.barSegs[0].width) === 100 &&
      rowB && rowB.name === TOPIC_B && rowB.meta === '1 quick check · 2 flashcards' && rowB.sideText.join('|') === '0 of 3 strong|0 due · 100% checks' && rowB.barAria === '0 mastered, 0 familiar, 3 learning, 0 new' && segOk(rowB) && rowB.barSegs.length === 1 && rowB.barSegs[0].cls === 'is-learning' && parseFloat(rowB.barSegs[0].width) === 100;
    check('topic rows include both seeded alpha/beta topics with mastery bar segments, strong count, due count and accuracy text',
      !!topicsOk, J({ rowA: rowA && { name: rowA.name, meta: rowA.meta, side: rowA.sideText, aria: rowA.barAria, segs: rowA.barSegs }, rowB: rowB && { name: rowB.name, meta: rowB.meta, side: rowB.sideText, aria: rowB.barAria, segs: rowB.barSegs } }));

    const rec = m1.recent || [];
    const recPills = rec.map(r => r.pill);
    const recCls = rec.map(r => (r.pillCls || '').replace('review-result-pill', '').trim());
    const recentOk = rec.length >= 7 && recPills.slice(0, 7).join(',') === 'Hard,Easy,Again,Good,Good,Correct,Missed' && recCls.slice(0, 7).join(',') === 'is-neutral,is-correct,is-wrong,is-correct,is-correct,is-correct,is-wrong' &&
      rec[6].prompt === QUIZ_A.question && rec[6].metas[1] === 'You chose "2/3" · Correct: "3/6"' && rec[6].metas[0].indexOf(TOPIC_A + ' · Quick check') === 0 &&
      ['Correct', 'Missed', 'Good', 'Again'].every(p => recPills.includes(p)) && rec[5].prompt === QUIZ_B.question && rec.some(r => r.metas[0] && r.metas[0].indexOf(TOPIC_B + ' · Flashcard') === 0);
    check('recent attempts list shows the 7 attempts newest-first with Hard/Easy/Again/Good/Good/Correct/Missed pills and the missed-quiz chosen/correct text',
      recentOk, J({ n: rec.length, pills: recPills, cls: recCls, r6: rec[6], r5: rec[5] }));

    await flatCheck('map-light', ['#reviewOverlay', '#reviewOpenBtn']);
    const matMap = await materialSnap();
    for (const k of ['#reviewPanel', '.pg-stat', '.review-topic-row', '.review-topic-row .review-bar', '.review-bar span', '.review-recent-row', '.pg-btn.is-primary']) {
      if (!matMap[k] || !matFlat({ [k]: matMap[k] })) flatBad.push({ label: 'material-map-light', key: k, rec: matMap[k] });
    }
    await shot('08-review-map-light');
    await clickSel('#reviewTabReview');
    const backOk = await waitFor("ZivoReview.state().tab === 'review' && !!document.querySelector('#reviewBody .review-empty, #reviewBody .review-card')", 4000);
    const s16 = await overlaySnap();
    check('switching back to the Review tab restores the room without losing it (caught-up state, counts intact)',
      backOk && s16.st.tab === 'review' && s16.tabReviewSel === 'true' && s16.tabMapSel === 'false' && s16.empty && s16.empty.title === 'All caught up.' && s16.counts === expDoneCounts,
      J({ backOk, tab: s16.st && s16.st.tab, empty: s16.empty && s16.empty.title, counts: s16.counts, expDoneCounts }));

    // ── 10. Shortcut suppression, focus trap, Escape, backdrop ────────────
    const sT0 = await overlaySnap();
    await key('g'); await key('p'); await sleep(150);
    const sT1 = await overlaySnap();
    const chordState = await ev("({ pending: (typeof ZivoShortcuts === 'object' && ZivoShortcuts.chordPending) ? ZivoShortcuts.chordPending() : null, hintHidden: document.getElementById('chordHint') ? document.getElementById('chordHint').hidden : null })");
    check('background shortcuts are ignored while the overlay is open: g then p leaves the page on tutor and the dialog open',
      sT0.open === true && sT1.open === true && sT1.overlayHidden === false && sT1.bodyPage === 'tutor' && sT1.activePageLink === 'tutor' && chordState.pending === false && chordState.hintHidden === true,
      J({ open: sT1.open, page: sT1.bodyPage, active: sT1.activePageLink, chord: chordState }));

    await ev("document.getElementById('reviewClose').focus()");
    const desc = async () => ev("(() => { const a = document.activeElement; const p = document.getElementById('reviewPanel'); return { id: a ? (a.id || '') : '', text: a ? (a.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 28) : '', inPanel: !!(p && a && p.contains(a)) }; })()");
    const tabSeq = [await desc()];
    for (let i = 0; i < 8; i++) { await key('Tab'); tabSeq.push(await desc()); }
    const ids = tabSeq.map(x => x.id);
    // In the caught-up empty state the in-room buttons are: Practice all N items, Open learning map, Done.
    const wrapOk = tabSeq.every(x => x.inPanel) && ids[0] === 'reviewClose' && ids[1] === 'reviewTabReview' && ids[2] === '' && ids[3] === '' && ids[4] === '' && tabSeq[4].text === 'Done' && ids[5] === 'reviewClose' && ids[6] === 'reviewTabReview';
    await ev("document.getElementById('reviewClose').focus()");
    await key('Tab', ['shift']);
    const backWrap = await desc();
    await key('Tab');
    const fwdWrap = await desc();
    check('Tab is trapped inside the dialog: focus cycles close -> tabs -> room buttons -> Done -> wraps to close; Shift+Tab from close wraps to Done',
      wrapOk && backWrap.inPanel && backWrap.text === 'Done' && fwdWrap.inPanel && fwdWrap.id === 'reviewClose',
      J({ tabSeq: tabSeq.map(x => x.id || x.text), backWrap, fwdWrap }));

    await key('Escape');
    const escClosed = await waitFor("document.getElementById('reviewOverlay').hidden === true", 3000);
    const sE = await overlaySnap();
    check('Escape closes the overlay, unlocks the body and restores focus to #reviewOpenBtn',
      escClosed && sE.overlayHidden === true && sE.open === false && sE.bodyClass === false && sE.expanded === 'false' && sE.activeId === 'reviewOpenBtn',
      J({ escClosed, hidden: sE.overlayHidden, bodyClass: sE.bodyClass, expanded: sE.expanded, active: sE.activeId }));

    // backdrop pointerdown closes; inside click does not
    await clickSel('#reviewOpenBtn');
    await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    const hitBackdrop = await ev("(() => { const h = document.elementFromPoint(8, 450); return { id: h ? h.id : '', cls: h && typeof h.className === 'string' ? h.className : '' }; })()");
    await mouseClick(8, 450);
    const bdClosed = await waitFor("document.getElementById('reviewOverlay').hidden === true", 3000);
    const sB = await overlaySnap();
    await clickSel('#reviewOpenBtn');
    await waitFor("!!document.querySelector('#reviewBody .review-empty') && !ZivoReview.state().loading", 5000);
    await clickSel('#reviewTitle');
    await sleep(180);
    const insideStays = await ev("ZivoReview.isOpen() && !document.getElementById('reviewOverlay').hidden");
    await clickSel('#reviewClose');
    const closeBtnOk = await waitFor("document.getElementById('reviewOverlay').hidden === true", 3000);
    const sB2 = await overlaySnap();
    check('backdrop pointerdown closes the overlay and clears the body lock; clicking inside the panel keeps it open; the close button closes and restores focus to the opener',
      hitBackdrop.id === 'reviewOverlay' && bdClosed && sB.overlayHidden === true && sB.expanded === 'false' && sB.bodyClass === false && insideStays === true && closeBtnOk && sB2.activeId === 'reviewOpenBtn' && sB2.overlayHidden === true,
      J({ hitBackdrop, bdClosed, afterBackdrop: { active: sB.activeId, hidden: sB.overlayHidden, bodyClass: sB.bodyClass }, insideStays, closeBtnOk, afterClose: { active: sB2.activeId } }));

    // ── 11. Inline flashcard deck persistence ─────────────────────────────
    const deckSeed = db({ cmd: 'seed', sessions: [{ id: DECK, turns: [{ user: 'qa-review deck: inline flashcard persistence', reply: 'Here is a short deck to help you remember three facts.', blocks: [DECK_CARDS] }], grades: [{ block_index: 0, card_index: 0, grade: 'good' }] }] });
    const deckMid = deckSeed.sessions[0].mids[0];
    parkForeign();
    await load('chat=' + DECK, { theme: 'light' });
    const deckReady1 = await waitFor("!!document.querySelector('#thread .lb-fc-card-wrap') && (document.querySelector('#thread .lb-fc-count') || {}).textContent === '1 of 3 known'", 8000);
    const d1 = await deckSnap();
    const deckItems1 = db({ cmd: 'items', session: DECK }).items;
    const dCard0 = deckItems1.find(i => i.card_index === 0), dCard1 = deckItems1.find(i => i.card_index === 1);
    check('inline deck hydration: pre-graded card 0 (good) shows "1 of 3 known" and starts on card 1\'s front, excluding it from the initial queue',
      deckReady1 && d1 && d1.count === '1 of 3 known' && d1.side === 'Question' && d1.text === DECK_CARDS.cards[1].front && d1.isBack === false && d1.showHidden === false && d1.againHidden === true && d1.gotHidden === true && d1.doneHidden === true &&
      dCard0.last_grade === 'good' && dCard0.reps === 1 && dCard1.last_grade === null && dCard1.reps === 0 && deckItems1.length === 3,
      J({ ready: deckReady1, deck: d1, card0: { g: dCard0 && dCard0.last_grade, reps: dCard0 && dCard0.reps }, card1: { g: dCard1 && dCard1.last_grade, reps: dCard1 && dCard1.reps } }));

    await clickSel('#thread .lb-fc-show');
    await waitFor("document.querySelector('#thread .lb-fc-got').hidden === false && document.querySelector('#thread .lb-fc-again').hidden === false", 3000);
    const d2 = await deckSnap();
    await clickSel('#thread .lb-fc-got');
    const d3ok = await waitFor("(document.querySelector('#thread .lb-fc-count') || {}).textContent === '2 of 3 known'", 3000);
    const d3 = await deckSnap();
    let dPoll1 = null;
    for (let k = 0; k < 30; k++) { dPoll1 = db({ cmd: 'items', session: DECK }).items.find(i => i.card_index === 1); if (dPoll1 && dPoll1.last_grade === 'good' && dPoll1.reps === 1) break; await sleep(120); }
    const deckAtt1 = db({ cmd: 'attempts', session: DECK }).attempts;
    const lastDeckAtt1 = deckAtt1[deckAtt1.length - 1];
    check('Got it on card 1 reveals the back first, posts /api/review/grade (DB good, reps 1) and advances the deck to "2 of 3 known" on card 2',
      d2 && d2.side === 'Answer' && d2.text === DECK_CARDS.cards[1].back && d2.againHidden === false && d2.gotHidden === false &&
      d3ok && d3 && d3.count === '2 of 3 known' && d3.text === DECK_CARDS.cards[2].front && d3.isBack === false && d3.showHidden === false &&
      dPoll1 && dPoll1.last_grade === 'good' && dPoll1.reps === 1 && dPoll1.lapses === 0 && dPoll1.interval_days === 1 && dPoll1.due === false &&
      deckAtt1.length === 2 && lastDeckAtt1.item_id === dPoll1.id && lastDeckAtt1.item_kind === 'flashcard' && lastDeckAtt1.grade === 'good' && lastDeckAtt1.is_correct === true && lastDeckAtt1.session_id === DECK,
      J({ flipped: d2, d3, poll: dPoll1 && { g: dPoll1.last_grade, reps: dPoll1.reps, int: dPoll1.interval_days }, att: lastDeckAtt1 && { k: lastDeckAtt1.item_kind, g: lastDeckAtt1.grade, ok: lastDeckAtt1.is_correct } }));

    await send('Page.reload'); await waitReady(); await bring();
    const deckReady2 = await waitFor("!!document.querySelector('#thread .lb-fc-card-wrap') && (document.querySelector('#thread .lb-fc-count') || {}).textContent === '2 of 3 known'", 8000);
    const d4 = await deckSnap();
    const reloadOk = deckReady2 && d4 && d4.count === '2 of 3 known' && d4.text === DECK_CARDS.cards[2].front && d4.isBack === false && d4.showHidden === false && d4.doneHidden === true;
    await clickSel('#thread .lb-fc-show');
    await waitFor("document.querySelector('#thread .lb-fc-got').hidden === false", 3000);
    await clickSel('#thread .lb-fc-got');
    const d5ok = await waitFor("(document.querySelector('#thread .lb-fc-count') || {}).textContent === '3 of 3 known' && document.querySelector('#thread .lb-fc-done').hidden === false", 3000);
    const d5 = await deckSnap();
    let dPoll2 = null;
    for (let k = 0; k < 30; k++) { dPoll2 = db({ cmd: 'items', session: DECK }).items.find(i => i.card_index === 2); if (dPoll2 && dPoll2.last_grade === 'good' && dPoll2.reps === 1) break; await sleep(120); }
    await clickSel('#thread .lb-fc-review');
    const d6ok = await waitFor("(document.querySelector('#thread .lb-fc-count') || {}).textContent === '0 of 3 known' && !document.querySelector('#thread .lb-fc-card').hidden", 3000);
    const d6 = await deckSnap();
    check('reload keeps "2 of 3 known" starting on card 2; Got it completes the deck (3 of 3, DB good); Review all again resets UI to "0 of 3 known" on card 0',
      reloadOk && d5ok && d5 && d5.count === '3 of 3 known' && d5.doneHidden === false && d5.flipHidden === true && d5.doneText === 'Deck complete. You knew all 3 cards. Review again any time.' && d5.reviewHidden === false && dPoll2 && dPoll2.last_grade === 'good' && dPoll2.reps === 1 &&
      d6ok && d6 && d6.count === '0 of 3 known' && d6.text === DECK_CARDS.cards[0].front && d6.isBack === false && d6.doneHidden === true && d6.showHidden === false && d6.flipHidden === false,
      J({ reloadOk, d4, d5, poll2: dPoll2 && { g: dPoll2.last_grade, reps: dPoll2.reps }, d6 }));

    await clickSel('#thread .lb-fc-show');
    await waitFor("document.querySelector('#thread .lb-fc-again').hidden === false", 3000);
    await clickSel('#thread .lb-fc-again');
    const d7ok = await waitFor("(document.querySelector('#thread .lb-fc-text') || {}).textContent === " + JSON.stringify(DECK_CARDS.cards[1].front) + " && (document.querySelector('#thread .lb-fc-count') || {}).textContent === '0 of 3 known'", 3000);
    const d7 = await deckSnap();
    let dPoll0 = null;
    for (let k = 0; k < 30; k++) { dPoll0 = db({ cmd: 'items', session: DECK }).items.find(i => i.card_index === 0); if (dPoll0 && dPoll0.last_grade === 'again') break; await sleep(120); }
    const deckItemsEnd = db({ cmd: 'items', session: DECK }).items;
    const deckAttEnd = db({ cmd: 'attempts', session: DECK }).attempts;
    const lastDeckAtt = deckAttEnd[deckAttEnd.length - 1];
    const gapDeckAgain = dPoll0 ? (Date.parse(dPoll0.due_at) - Date.parse(dPoll0.last_reviewed_at)) / 1000 : NaN;
    check('Again on inline card 0 posts /api/review/grade: DB last_grade again, lapses 1, reps 2, ~10 min reschedule, attempt row logged; deck stays "0 of 3 known" and rotates to card 1',
      d7ok && d7 && d7.count === '0 of 3 known' && d7.text === DECK_CARDS.cards[1].front && d7.isBack === false && d7.showHidden === false &&
      dPoll0 && dPoll0.last_grade === 'again' && dPoll0.lapses === 1 && dPoll0.reps === 2 && dPoll0.interval_days === 0 && dPoll0.due === false && Math.abs(gapDeckAgain - 600) <= 2 &&
      lastDeckAtt && lastDeckAtt.item_id === dPoll0.id && lastDeckAtt.item_kind === 'flashcard' && lastDeckAtt.grade === 'again' && lastDeckAtt.is_correct === false &&
      deckItemsEnd.find(i => i.card_index === 1).last_grade === 'good' && deckItemsEnd.find(i => i.card_index === 2).last_grade === 'good',
      J({ d7ok, deck: d7, card0: dPoll0 && { g: dPoll0.last_grade, lapses: dPoll0.lapses, reps: dPoll0.reps, int: dPoll0.interval_days, gap: gapDeckAgain, due: dPoll0.due }, att: lastDeckAtt && { g: lastDeckAtt.grade, ok: lastDeckAtt.is_correct, k: lastDeckAtt.item_kind } }));

    // ── 12. Live history quiz -> /api/quiz_answer enrichment ──────────────
    const liveSeed = db({ cmd: 'seed', sessions: [{ id: LIVE, turns: [{ user: 'qa-review live: quiz answer enrichment', reply: 'Mitochondria make most of the cell ATP through respiration. Try the quick check below.', quiz: QUIZ_LIVE }] }] });
    const liveMid = liveSeed.sessions[0].mids[0];
    parkForeign();
    const sumLive0 = await getSummary();
    const liveItem0 = db({ cmd: 'items', session: LIVE }).items[0];
    const baseAttempts = sumLive0.attempts_total;
    await load('chat=' + LIVE, { theme: 'light' });
    const liveReady = await waitFor("!!document.querySelector('#thread .quiz') && document.getElementById('reviewDueBadge').hidden === false && document.getElementById('reviewDueBadge').textContent === " + JSON.stringify(String(sumLive0.due_now)), 8000);
    const liveSnap0 = await ev("(() => { const q = document.querySelector('#thread .quiz'); const b = document.getElementById('reviewDueBadge'); return { badgeHidden: b.hidden, badgeText: b.textContent, opts: q.querySelectorAll('.quiz-option').length, answered: q.classList.contains('answered') }; })()");
    await clickSel('#thread .quiz .quiz-option');
    const liveUiOk = await waitFor("(() => { const q = document.querySelector('#thread .quiz'); return q.classList.contains('answered') && /Not quite\\. The correct answer is D\\./.test((q.querySelector('.quiz-feedback') || {}).textContent || ''); })()", 4000);
    const liveBadgeOk = await waitFor("document.getElementById('reviewDueBadge').hidden === true", 5000);
    let liveAfter = null, liveAtts = [], metaLive1 = null;
    for (let k = 0; k < 30; k++) {
      liveAfter = db({ cmd: 'items', session: LIVE }).items[0];
      liveAtts = db({ cmd: 'attempts', session: LIVE }).attempts;
      metaLive1 = db({ cmd: 'meta', session: LIVE });
      const notes = (metaLive1.session.metadata && metaLive1.session.metadata.pending_notes) || [];
      if (liveAfter.last_grade === 'again' && liveAtts.length === 1 && notes.length === 1) break;
      await sleep(120);
    }
    const liveNotes1 = (metaLive1.session.metadata && metaLive1.session.metadata.pending_notes) || [];
    const gapLiveWrong = liveAfter ? (Date.parse(liveAfter.due_at) - Date.parse(liveAfter.last_reviewed_at)) / 1000 : NaN;
    check('live history quiz pick posts /api/quiz_answer: answer sheet updates, DB logs a wrong attempt + ~10 min reschedule, a quick-check pending note is queued and the badge drops to 0',
      liveReady && sumLive0.due_now === 1 && liveSnap0.opts === 4 && liveSnap0.answered === false && liveSnap0.badgeText === '1' &&
      liveUiOk && liveBadgeOk && liveAfter.id === liveItem0.id && liveAfter.last_grade === 'again' && liveAfter.reps === 1 && liveAfter.lapses === 1 && liveAfter.due === false && Math.abs(gapLiveWrong - 600) <= 2 &&
      liveAtts.length === 1 && liveAtts[0].item_id === liveItem0.id && liveAtts[0].item_kind === 'quiz' && liveAtts[0].selected === 0 && liveAtts[0].is_correct === false && liveAtts[0].grade === 'again' &&
      liveNotes1.length === 1 && /Quick-check result/.test(liveNotes1[0]) && liveNotes1[0].indexOf('quick check in message ' + liveMid + ', the learner chose option A') !== -1,
      J({ ready: liveReady, uiOk: liveUiOk, badgeOk: liveBadgeOk, item: liveAfter && { g: liveAfter.last_grade, reps: liveAfter.reps, lapses: liveAfter.lapses, due: liveAfter.due, gap: gapLiveWrong }, att: liveAtts[0] && { sel: liveAtts[0].selected, ok: liveAtts[0].is_correct, g: liveAtts[0].grade }, notes: liveNotes1.length }));

    const rLive = await apiPost('/api/quiz_answer', { session_id: LIVE, message_id: liveMid, answer: 3, elapsed_ms: 250 });
    const bLive = rLive.body || {};
    const liveAfter2 = db({ cmd: 'items', session: LIVE }).items[0];
    const liveAtts2 = db({ cmd: 'attempts', session: LIVE }).attempts;
    const metaLive2 = db({ cmd: 'meta', session: LIVE });
    const liveNotes2 = (metaLive2.session.metadata && metaLive2.session.metadata.pending_notes) || [];
    const gapLiveGood = liveAfter2 ? (Date.parse(liveAfter2.due_at) - Date.parse(liveAfter2.last_reviewed_at)) / 1000 : NaN;
    const detailLive = await apiGet('/api/sessions/' + LIVE);
    const lmsg = (detailLive.body.messages || []).find(m => m.role === 'assistant') || {};
    const lri = lmsg.review_items || [];
    const rs = bLive.review_summary || null;
    const liveDbMsg = (metaLive2.messages || []).find(m => m.role === 'assistant') || {};
    const liveChecks = {
      status: rLive.status === 200 && bLive.ok === true, correct: bLive.correct === true && bLive.correct_answer === 3, attemptFlags: bLive.first_attempt === false && bLive.attempts === 2,
      itemLink: bLive.item_id === liveItem0.id && bLive.last_grade === 'good', texts: bLive.selected_text === 'Mitochondria' && bLive.correct_text === 'Mitochondria' && /Mitochondria make most of the cell ATP/.test(bLive.explanation || ''),
      summary: !!rs && rs.due_now === 0 && rs.attempts_total === baseAttempts + 2 && rs.total_items >= sumLive0.total_items && rs.learning >= sumLive0.learning,
      dbItem: liveAfter2.last_grade === 'good' && liveAfter2.reps === 2 && liveAfter2.lapses === 1 && liveAfter2.interval_days === 1 && liveAfter2.streak === 1 && liveAfter2.due === false && Math.abs(gapLiveGood - 86400) <= 2,
      dbAtt: liveAtts2.length === 2 && liveAtts2[1].selected === 3 && liveAtts2[1].is_correct === true && liveAtts2[1].grade === 'good' && liveAtts2[1].elapsed_ms === 250,
      notes: liveNotes2.length === 2 && /chose option D/.test(liveNotes2[1]),
      detail: detailLive.status === 200 && lri.length === 1 && lri[0].id === liveItem0.id && lri[0].last_grade === 'good' && lri[0].reps === 2 && lri[0].status === 'learning' && lri.every(r => !('answer' in r) && !('explanation' in r) && !('options' in r)) && lmsg.quiz_answer === 3,
      dbFlag: liveDbMsg.quiz_answer === 3 && !!liveDbMsg.quiz_answered_at,
    };
    check('POST /api/quiz_answer returns enriched fields (correct, correct_answer, first_attempt, attempts, item_id, last_grade, review_summary), queues a second note and GET /api/sessions/<id> exposes review_items',
      Object.values(liveChecks).every(Boolean),
      J({ failed: Object.keys(liveChecks).filter(k => !liveChecks[k]), keys: Object.keys(bLive).join(','), itemId: bLive.item_id, liveItem0: liveItem0.id, first: bLive.first_attempt, att: bLive.attempts, sel: liveAtts2[1] && liveAtts2[1].selected, ems: liveAtts2[1] && liveAtts2[1].elapsed_ms, rs: rs && { due: rs.due_now, att: rs.attempts_total, total: rs.total_items, learning: rs.learning, wantAtt: baseAttempts + 2, baseL: sumLive0.learning }, gap: gapLiveGood, notes: liveNotes2.length, lri: lri.map(r => ({ id: r.id, g: r.last_grade, reps: r.reps, st: r.status })), qa: lmsg.quiz_answer, dbQa: liveDbMsg.quiz_answer, dbFlag: !!liveDbMsg.quiz_answered_at, note2: (liveNotes2[1] || '').slice(0, 140) }, 900));

    await load('chat=' + LIVE, { theme: 'light' });
    const liveReloadOk = await waitFor("(() => { const q = document.querySelector('#thread .quiz'); return !!q && q.classList.contains('answered') && q.dataset.chosen === '3' && !!q.querySelector('.quiz-option.correct'); })()", 8000);
    const liveReload = await ev("(() => { const q = document.querySelector('#thread .quiz'); const b = document.getElementById('reviewDueBadge'); return { chosen: q ? q.dataset.chosen : null, correct: q ? q.querySelectorAll('.quiz-option.correct').length : 0, fb: q ? (q.querySelector('.quiz-feedback') || {}).textContent || '' : '', badgeHidden: b.hidden, badgeText: b.textContent }; })()");
    check('reloading the live quiz chat restores the saved answer (D / correct) from quiz_answer and the badge stays hidden at 0 due',
      liveReloadOk && liveReload.chosen === '3' && liveReload.correct === 1 && /^Correct\./.test(liveReload.fb) && liveReload.badgeHidden === true,
      J({ liveReloadOk, liveReload }));

    // ── 13. Responsive + dark + flat audit ────────────────────────────────
    for (const cfg of [{ name: '390x844-dark', w: 390, h: 844, dpr: 3, mobile: true }, { name: '280x653-dark', w: 280, h: 653, dpr: 2, mobile: true }]) {
      // Re-seed the responsive session for every viewport so its 3 items are due again.
      db({ cmd: 'delete', sessions: [RESP] });
      db({ cmd: 'seed', sessions: [{ id: RESP, turns: [{ user: TOPIC_RESP, reply: 'Seven times eight is fifty-six. Here are two cards to lock it in.', quiz: QUIZ_RESP, blocks: [FC_RESP] }], grades: [] }] });
      parkForeign();
      await viewport(cfg.w, cfg.h, cfg.mobile, cfg.dpr);
      await load('chat=' + RESP, { theme: 'dark' });
      await ev("ZivoReview.open('review')");
      const rReady = await waitFor("(() => { const s = ZivoReview.state(); return s.open && !s.loading && s.items === 3 && !!document.querySelector('#reviewBody .review-option'); })()", 6000);
      const r1 = await overlaySnap();
      const fit1 = r1.overlayHidden === false && r1.overlayRect.l === 0 && r1.overlayRect.t === 0 && Math.abs(r1.overlayRect.w - cfg.w) < 1 && Math.abs(r1.overlayRect.h - cfg.h) < 1 &&
        r1.panelRect.l >= -0.5 && r1.panelRect.t >= -0.5 && r1.panelRect.r <= cfg.w + 0.5 && r1.panelRect.b <= cfg.h + 0.5 && r1.sw <= cfg.w + 1;
      const quizOptsFit = await ev("(() => { const p = document.getElementById('reviewPanel').getBoundingClientRect(); const bs = Array.from(document.querySelectorAll('#reviewBody .review-option')); return bs.length === 4 && bs.every(b => { const r = b.getBoundingClientRect(); return r.left >= p.left - 0.5 && r.right <= p.right + 0.5 && r.top >= 0 && r.bottom <= innerHeight + 0.5 && r.width > 60 && r.height >= 36; }); })()");
      const flatRoomBefore = flatBad.length;
      await flatCheck('room-' + cfg.name, ['#reviewOverlay', '#reviewOpenBtn']);
      const matRoomD = await materialSnap();
      const roomFlatOk = flatBad.length === flatRoomBefore && matRoomD['#reviewPanel'] && matRoomD['#reviewPanel'].bg === 'rgb(20, 22, 29)' && matRoomD['.review-option'] && matRoomD['.review-option'].bg === 'rgb(20, 23, 32)' && matFlat(matRoomD);
      await shot('resp-' + cfg.name + '-room');
      await clickSel('#reviewBody .review-option[data-option="1"]');
      const rFeedOk = await waitFor("!!document.querySelector('#reviewBody .review-feedback.is-correct') && !!document.getElementById('reviewNextBtn')", 6000);
      const rNext = await ev("(() => { const b = document.getElementById('reviewNextBtn'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); const p = document.getElementById('reviewPanel').getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, h: r.height, ok: r.left >= p.left - 0.5 && r.right <= p.right + 0.5 && r.top >= 0 && r.bottom <= innerHeight + 0.5 && r.height >= 32, text: b.textContent.replace(/\\s+/g, ' ').trim() }; })()");
      await clickSel('#reviewNextBtn');
      const rFcOk = await waitFor("ZivoReview.state().index === 1 && !!document.querySelector('#reviewBody .review-fc-card')", 5000);
      await clickSel('#reviewBody .review-fc-card');
      const rGradesOk = await waitFor("document.querySelectorAll('#reviewBody .review-grade-btn').length === 4", 4000);
      const rGrades = await ev("(() => { const wrap = document.querySelector('#reviewBody .review-grades'); if (wrap) wrap.scrollIntoView({ block: 'center' }); const p = document.getElementById('reviewPanel').getBoundingClientRect(); const out = Array.from(document.querySelectorAll('#reviewBody .review-grade-btn')).map(b => { const r = b.getBoundingClientRect(); return { g: b.dataset.grade, w: Math.round(r.width), h: Math.round(r.height), fit: r.left >= p.left - 0.5 && r.right <= p.right + 0.5 && r.top >= 0 && r.bottom <= innerHeight + 0.5, d: b.disabled }; }); return out; })()");
      await clickSel('#reviewBody .review-grade-btn[data-grade="good"]');
      const rAdvOk = await waitFor("ZivoReview.state().index === 2 && !!document.querySelector('#reviewBody .review-fc-card')", 6000);
      await ev("ZivoReview.open('map')");
      const rMapOk = await waitFor("!!document.querySelector('#reviewTopicList .review-topic-row') && !ZivoReview.state().masteryLoading", 6000);
      const rm = await mapSnap();
      const rRow = rm.topics.find(t => t.topic === TOPIC_RESP);
      const stackOk = !!rRow && rRow.cols === 2 && rRow.barColStart === '1' && rRow.barColEnd === '-1' && Math.abs(rRow.barRect.l - rRow.rowRect.l) <= 1.5 && Math.abs(rRow.barRect.r - rRow.rowRect.r) <= 1.5 && rRow.barRect.t >= rRow.mainRect.b - 1 && rRow.barRect.t >= rRow.sideRect.b - 1 && rRow.rowRect.r <= r1.panelRect.r + 0.5 && rRow.rowRect.l >= r1.panelRect.l - 0.5;
      const flatMapBefore = flatBad.length;
      await flatCheck('map-' + cfg.name, ['#reviewOverlay', '#reviewOpenBtn']);
      const matMapD = await materialSnap();
      const mapFlatOk = flatBad.length === flatMapBefore && matMapD['#reviewPanel'] && matMapD['#reviewPanel'].bg === 'rgb(20, 22, 29)' && matMapD['.review-topic-row'] && matMapD['.pg-stat'] && matFlat(matMapD);
      const sMap = await overlaySnap();
      const mapFit = sMap.panelRect.l >= -0.5 && sMap.panelRect.r <= cfg.w + 0.5 && sMap.panelRect.b <= cfg.h + 0.5 && sMap.sw <= cfg.w + 1 && sMap.overlayHidden === false;
      await shot('resp-' + cfg.name + '-map');
      await ev("ZivoReview.close(false)");
      await waitFor("document.getElementById('reviewOverlay').hidden === true", 3000);
      const sub = {
        ready: rReady, theme: r1.theme === 'dark', fit1, progress: r1.progress === 'Item 1 of 3', quizOptsFit, roomFlatOk, feed: rFeedOk, nextBtn: rNext.ok && rNext.text === 'Next item', fc: rFcOk, grades: rGradesOk && rGrades.length === 4 && rGrades.every(g => g.fit && g.h >= 44 && g.w >= 44 && !g.d), adv: rAdvOk, map: rMapOk, stack: stackOk, mapFlatOk, mapFit,
        stackDetail: rRow ? { cols: rRow.cols, colStart: rRow.barColStart, colEnd: rRow.barColEnd, row: rRow.rowRect, bar: rRow.barRect, main: rRow.mainRect, side: rRow.sideRect } : null,
        sw: r1.sw, swMap: sMap.sw, vw: cfg.w, panel: r1.panelRect, panelMap: sMap.panelRect, flat: flatBad.slice(-2), mat: { panel: matRoomD['#reviewPanel'], option: matRoomD['.review-option'], row: matMapD['.review-topic-row'], stat: matMapD['.pg-stat'] },
      };
      const ok = Object.keys(sub).slice(0, 15).every(k => sub[k] === true);
      check('responsive ' + cfg.name + ': overlay fits the viewport with no horizontal overflow, quiz options + grade buttons stay tappable, the topic row stacks its mastery bar full-width, and the flat audit (room + map + dark panel/cards) is clean',
        ok, J({ failed: Object.keys(sub).slice(0, 15).filter(k => sub[k] !== true), stackDetail: sub.stackDetail, sw: sub.sw, swMap: sub.swMap, vw: sub.vw, panel: sub.panel, panelMap: sub.panelMap, flat: sub.flat, mat: sub.mat }, 1100));
    }
    await viewport(1440, 900, false, 2);
    db({ cmd: 'delete', sessions: [RESP] });

    // ── 14. XSS / escaping ────────────────────────────────────────────────
    const xssSeed = db({ cmd: 'seed', sessions: [{ id: XSS, turns: [{ user: XSS_TOPIC, reply: 'Markup in this turn must stay text everywhere in the review room and learning map.', quiz: XSS_QUIZ, blocks: [XSS_FC] }] }] });
    const xssMid = xssSeed.sessions[0].mids[0];
    const xssItems = db({ cmd: 'items', session: XSS }).items;
    const xssQuizId = xssItems.find(i => i.kind === 'quiz').id;
    void xssMid;
    parkForeign();
    await load('', { theme: 'light' });
    await ev("window.__x = 0");
    parkForeign();
    await clickSel('#reviewOpenBtn');
    const xssReady = await waitFor("(() => { const s = ZivoReview.state(); return s.open && !s.loading && s.items === 3 && !!document.querySelector('#reviewBody .review-question'); })()", 6000);
    const x1 = await overlaySnap();
    const xRoom = await ev("(() => ({ x: window.__x || 0, tags: document.querySelectorAll('#reviewBody img, #reviewBody script, #reviewBody svg, #reviewBody b, #reviewBody iframe').length, handlers: document.querySelectorAll('#reviewBody [onerror], #reviewBody [onload], #reviewBody [onmouseover]').length, topic: (document.querySelector('#reviewBody .review-topic-pill') || {}).textContent || '', q: (document.querySelector('#reviewBody .review-question') || {}).textContent || '', opts: Array.from(document.querySelectorAll('#reviewBody .review-option-text')).map(e => e.textContent), rawImgInHtml: document.getElementById('reviewBody').innerHTML.indexOf('<img') !== -1 }))()");
    const xRoomOk = xssReady && xRoom.x === 0 && xRoom.tags === 0 && xRoom.handlers === 0 && xRoom.topic === XSS_TOPIC && xRoom.q === XSS_QUIZ.question && xRoom.opts.join('|') === XSS_QUIZ.options.join('|') && xRoom.rawImgInHtml === false && x1.current.id === xssQuizId;
    await clickSel('#reviewTabMap');
    const xMapReady = await waitFor("!!document.querySelector('#reviewTopicList .review-topic-row') && !ZivoReview.state().masteryLoading", 6000);
    const xm = await mapSnap();
    const xRow = xm.topics.find(t => t.topic === XSS_TOPIC);
    const xMap = await ev("(() => ({ x: window.__x || 0, tags: document.querySelectorAll('#reviewBody img, #reviewBody script, #reviewBody svg, #reviewBody iframe').length, handlers: document.querySelectorAll('#reviewBody [onerror], #reviewBody [onload], #reviewBody [onmouseover]').length }))()");
    const xRowRaw = await ev("(() => { const r = document.querySelector('#reviewTopicList .review-topic-row'); return r ? { rawImg: r.innerHTML.indexOf('<img') !== -1, rawScript: r.innerHTML.indexOf('<script') !== -1 } : null; })()");
    const xMapOk = xMapReady && !!xRow && xRow.name === XSS_TOPIC && xMap.x === 0 && xMap.tags === 0 && xMap.handlers === 0 && xRowRaw && xRowRaw.rawImg === false && xRowRaw.rawScript === false;
    check('XSS: markup in the session topic, quiz question, options and deck renders as literal text with no injected nodes/handlers and window.__x stays 0 in both the review room and the learning map',
      xRoomOk && xMapOk, J({ xRoomOk, xRoom, xMapOk, xRow: xRow && xRow.name, xMap, xRowRaw }));
    await key('Escape');
    await waitFor("document.getElementById('reviewOverlay').hidden === true", 3000);

    // ── 15. Final audits ──────────────────────────────────────────────────
    check('flat audit: no gradients, shadows, text-shadows, filters or backdrop blur on any visible review overlay element (panel, cards, options, buttons, stats, topic rows, recent rows) or the sidebar Review button, in light room/map and dark 390/280',
      flatBad.length === 0, J(flatBad.slice(0, 5), 700));
    const allErrs = errors.concat(consoleErrors.map(e => 'console: ' + e));
    check('no uncaught page exceptions or console errors across the whole review QA run', allErrs.length === 0, allErrs.slice(0, 4).join(' | '));
  } catch (e) {
    console.error('REVIEW QA FATAL', e && e.stack ? e.stack : e);
    try { await shot('fatal'); } catch (err) {}
    exitCode = 2;
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { if (targetId) await fetch(CDP + '/json/close/' + targetId); } catch (e) {}
    cleanup();
    console.log('\nREVIEW QA SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=' + OUT);
    if (fail) console.log('Failures:\n - ' + failures.join('\n - '));
    process.exit(exitCode || (fail ? 1 : 0));
  }
})();
