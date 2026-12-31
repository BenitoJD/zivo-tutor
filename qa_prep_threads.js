#!/usr/bin/env node
// Zivo MCQ Ask Zivo per-question chat threads browser E2E:
// each question owns its own thread, moving to the next question starts a
// fresh chat with empty coach history, earlier question chats stay stored and
// return when that question is reopened, New clears only the current thread,
// and the shelf keeps its own separate desk thread.
const { spawnSync } = require('child_process');
const path = require('path');
const { connect, sleep } = require('./qa_lib.js');
const ROOT = __dirname;
const PY = path.join(ROOT, '.venv/bin/python');
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '  ' + String(detail || '').slice(0, 3000)));
  if (ok) pass++; else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 1200) : '')); }
}
function db(script) {
  const r = spawnSync(PY, ['-c', script], {
    cwd: ROOT, encoding: 'utf8', timeout: 60000,
    env: Object.assign({}, process.env, { ZIVO_DATABASE_URL: process.env.ZIVO_QA_DATABASE_URL || 'postgresql:///zivo_tutor_test' })
  });
  if (r.status !== 0) throw new Error('db failed ' + (r.stderr || r.stdout).slice(0, 1500));
  return r.stdout.trim();
}

(async () => {
  let seed = null;
  let c = null;
  const cleanup = () => {
    if (!seed) return;
    try {
      db(`
import json, os
os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db, tenant
seed = ${JSON.stringify(seed)}
tenant.activate('public', None)
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
        conn.execute("DELETE FROM catalog.items WHERE id = ANY(%s::bigint[])", (seed['item_ids'],))
        conn.execute("DELETE FROM catalog.topics WHERE id = %s", (seed['topic_id'],))
print('{"clean":true}')
`.trim());
    } catch (e) { console.log('cleanup warning:', String(e.message || e).slice(0, 300)); }
  };

  try {
    seed = JSON.parse(db(`
import json, os, uuid
os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import history_db, tenant, catalog_seed, quiz_packs
tenant.activate('public', None)
history_db.init_db()
catalog_seed.ensure_catalog(force=True)
slug = 'qa-thread-' + uuid.uuid4().hex[:8]
title = 'Thread QA ' + slug[-4:]
with history_db._raw_connect('public') as conn:
    with conn.transaction():
        conn.execute("TRUNCATE TABLE prep_item_history, prep_session_items, prep_sessions, prep_reports RESTART IDENTITY CASCADE")
        srow = conn.execute("SELECT id FROM catalog.subjects WHERE slug = 'polity' LIMIT 1").fetchone()
        sid = int(srow['id'])
        trow = conn.execute(
            "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
            "VALUES (%s, %s, %s, 'QA topic', 'active', 998) RETURNING id",
            (slug, title, sid)).fetchone()
        tid = int(trow['id'])
        ids = []
        for i in range(6):
            stem = '%s question %d: which option is right?' % (title, i + 1)
            options = ['Correct option %d' % (i + 1), 'Wrong option A', 'Wrong option B', 'Wrong option C']
            fp = quiz_packs.fingerprint({'question': stem, 'options': options})
            expl = {
                'core': 'Core explanation for question %d.' % (i + 1),
                'option_notes': ['Option note %d for question %d.' % (k, i + 1) for k in range(4)],
                'takeaway': 'Takeaway for question %d.' % (i + 1),
            }
            row = conn.execute(
                "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer_idx, explanation, "
                "source_ref, difficulty, cognitive, status, quality) "
                "VALUES (%s, %s, 'single_best', %s, %s, 0, %s, %s, 'easy', 'recall', 'approved', 80) RETURNING id",
                (fp, tid, stem, history_db._jsonb(options), history_db._jsonb(expl),
                 history_db._jsonb({'label': 'QA source'}))).fetchone()
            ids.append(int(row['id']))
print(json.dumps({'slug': slug, 'title': title, 'topic_id': tid, 'item_ids': ids}))
`.trim()));
    const cdp = await connect({ out: '/tmp/zivo_prep_threads_qa', w: 1440, h: 900 });
    c = cdp;
    const { ev, waitFor, send, errors, consoleErrors } = c;
    const pause = ms => sleep(ms);

    await send('Page.navigate', { url: c.APP + '/mcq/?qa=threads' });
    await pause(900);
    await ev("try{localStorage.removeItem('zivo-mcq-coach-v1');localStorage.removeItem('zivo-mcq-coach-v2');localStorage.setItem('zivo-mcq-coach','open');localStorage.setItem('zivo-theme','light');}catch(e){}");
    await send('Page.navigate', { url: c.APP + '/mcq/?qa=threads' });
    await pause(1000);
    const ready = await waitFor("document.readyState === 'complete' && typeof ZivoPrep === 'object' && !!document.getElementById('prepHome') && typeof ZivoMcqCoach === 'object'", 12000);
    check('Standalone /mcq/ app boots with ZivoPrep and ZivoMcqCoach', ready, await ev('location.href + " " + document.body.className'));
    await ev(`(() => {
      window.__threadAjax = [];
      const orig = window.fetch;
      window.fetch = function (u, o) {
        const p = orig.apply(this, arguments);
        p.then(function (r) {
          try {
            if (String(u).indexOf('/api/prep') >= 0) {
              const req = (o && o.body) ? String(o.body) : '';
              r.clone().text().then(function (t) { window.__threadAjax.push({ u: String(u), status: r.status, body: t, req: req }); });
            }
          } catch (e) {}
        });
        return p;
      };
      return true;
    })()`);
    await ev("(() => { const i = document.getElementById('prepSearchInput'); i.value = " + JSON.stringify(seed.title) + "; i.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    const found = await waitFor("document.querySelectorAll('#prepSearchResults .prep-result-row').length > 0 && document.getElementById('prepSearchResults').textContent.indexOf(" + JSON.stringify(seed.title) + ") >= 0", 7000);
    await ev("(() => { const t = [...document.querySelectorAll('#prepSearchResults .prep-result-row')].find(function (b) { return b.textContent.indexOf(" + JSON.stringify(seed.title) + ") >= 0; }); if (t) t.click(); return !!t; })()");
    const q1 = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && ZivoMcqCoach.state().context && ZivoMcqCoach.state().context.qno === '01'", 12000);
    await pause(350);
    const info1 = await ev("({ qno: (document.getElementById('prepQNo') || {}).textContent, ctx: ZivoMcqCoach.state().context, threadKey: ZivoMcqCoach.state().threadKey, msgs: ZivoMcqCoach.state().messages.length, item: ZivoPrep.state().current.item_id, stem: document.getElementById('prepStem').textContent })");
    check('Q.01 opens with a fresh thread keyed to its own question',
      found && q1 && info1.msgs === 0 && info1.threadKey === ('q:item:' + info1.item) && info1.ctx.qno === '01', info1);

    await ev("(() => { const i = document.getElementById('coachInput'); i.value = 'Q1 isolation check alpha'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('coachForm').requestSubmit(); return true; })()");
    const q1done = await waitFor("!ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 2 && !!document.querySelector('#coachThread .coach-bot-body')", 45000);
    await pause(250);
    const q1after = await ev("({ msgs: ZivoMcqCoach.state().messages.length, key: ZivoMcqCoach.state().threadKey, stored: JSON.parse(localStorage.getItem('zivo-mcq-coach-v2') || '{}') })");
    const q1storedKeys = Object.keys((q1after.stored || {}).threads || {});
    check('Q.01 chat saves under its own question thread',
      q1done && q1after.msgs === 2 && q1storedKeys.indexOf('q:item:' + info1.item) >= 0 &&
      q1after.stored.threads['q:item:' + info1.item].messages.length === 2,
      { msgs: q1after.msgs, key: q1after.key, keys: q1storedKeys });

    await ev("document.getElementById('prepOpt-0').click()");
    const answered1 = await waitFor("!!document.getElementById('prepFeedback') && !!document.getElementById('prepNextBtn')", 8000);
    await ev("document.getElementById('prepNextBtn').click()");
    const q2 = await waitFor("!!document.getElementById('prepStem') && document.getElementById('prepStem').textContent !== " + JSON.stringify(info1.stem) + " && ZivoPrep.state().current && ZivoPrep.state().current.ord === 1 && ZivoMcqCoach.state().context && ZivoMcqCoach.state().context.qno === '02'", 10000);
    await pause(250);
    const info2 = await ev("({ qno: (document.getElementById('prepQNo') || {}).textContent, ctx: ZivoMcqCoach.state().context, threadKey: ZivoMcqCoach.state().threadKey, msgs: ZivoMcqCoach.state().messages.length, rows: document.querySelectorAll('#coachThread .coach-msg').length, welcome: !!document.getElementById('coachWelcome'), threadText: document.getElementById('coachThread').textContent, item: ZivoPrep.state().current.item_id, stored: JSON.parse(localStorage.getItem('zivo-mcq-coach-v2') || '{}') })");
    const info2Keys = Object.keys((info2.stored || {}).threads || {});
    check('Moving to Q.02 opens a new empty thread with no Q.01 message while Q.01 history stays stored',
      answered1 && q2 && info2.ctx.qno === '02' && info2.msgs === 0 && info2.rows === 0 && info2.welcome &&
      !/Q1 isolation check alpha/.test(info2.threadText || '') && info2.threadKey === ('q:item:' + info2.item) &&
      info2.threadKey !== info1.threadKey && info2Keys.indexOf('q:item:' + info1.item) >= 0 &&
      info2.stored.threads['q:item:' + info1.item].messages.length === 2,
      { qno: info2.qno, key: info2.threadKey, msgs: info2.msgs, rows: info2.rows, welcome: info2.welcome, keys: info2Keys, hasQ1Text: /Q1 isolation check alpha/.test(info2.threadText || '') });

    await ev("(() => { const i = document.getElementById('coachInput'); i.value = 'Q2 isolation check beta'; i.dispatchEvent(new Event('input', { bubbles: true })); document.getElementById('coachForm').requestSubmit(); return true; })()");
    const q2done = await waitFor("!ZivoMcqCoach.state().pending && ZivoMcqCoach.state().messages.length >= 2 && !!document.querySelector('#coachThread .coach-bot-body')", 45000);
    await pause(250);
    const q2after = await ev(`(() => {
      const s = ZivoMcqCoach.state();
      const hits = (window.__threadAjax || []).filter(function (x) { return /\\/api\\/prep\\/coach$/.test(x.u); });
      const last = hits[hits.length - 1] || {}; let req = {}; try { req = JSON.parse(last.req || '{}'); } catch (e) {}
      const threadText = document.getElementById('coachThread').textContent;
      return {
        msgs: s.messages.length, key: s.threadKey, req: req,
        threadHasQ1: /Q1 isolation check alpha/.test(threadText),
        threadHasQ2: /Q2 isolation check beta/.test(threadText),
        storedKeys: Object.keys((JSON.parse(localStorage.getItem('zivo-mcq-coach-v2') || '{}').threads) || {})
      };
    })()`);
    const reqRaw = JSON.stringify(q2after.req || {});
    check('Q.02 coach request sends empty history and only Q.02 context, with no Q.01 text in the DOM or payload',
      q2done && q2after.msgs === 2 && q2after.req.context && q2after.req.context.ord === 1 &&
      q2after.req.context.item_id === info2.item && Array.isArray(q2after.req.history) && q2after.req.history.length === 0 &&
      !q2after.threadHasQ1 && q2after.threadHasQ2 && reqRaw.indexOf('Q1 isolation check alpha') < 0 &&
      reqRaw.indexOf('Q2 isolation check beta') >= 0 &&
      q2after.storedKeys.indexOf('q:item:' + info1.item) >= 0 && q2after.storedKeys.indexOf('q:item:' + info2.item) >= 0,
      { msgs: q2after.msgs, key: q2after.key, req: q2after.req, threadHasQ1: q2after.threadHasQ1, threadHasQ2: q2after.threadHasQ2, storedKeys: q2after.storedKeys });

    await ev("document.getElementById('prepTopicChip').click()");
    const shelf = await waitFor("!ZivoPrep.state().roomOpen && !!document.getElementById('prepHome') && ZivoMcqCoach.state().threadKey === 'desk'", 9000);
    await pause(300);
    const shelfInfo = await ev("({ key: ZivoMcqCoach.state().threadKey, msgs: ZivoMcqCoach.state().messages.length, welcome: !!document.getElementById('coachWelcome'), ctx: ZivoMcqCoach.state().context, storedKeys: Object.keys((JSON.parse(localStorage.getItem('zivo-mcq-coach-v2') || '{}').threads) || {}) })");
    check('Leaving to the shelf switches to the empty desk thread and keeps both question threads stored',
      shelf && shelfInfo.key === 'desk' && shelfInfo.msgs === 0 && shelfInfo.welcome && shelfInfo.ctx && shelfInfo.ctx.active === false &&
      shelfInfo.storedKeys.indexOf('q:item:' + info1.item) >= 0 && shelfInfo.storedKeys.indexOf('q:item:' + info2.item) >= 0,
      shelfInfo);

    await send('Page.reload');
    await pause(1000);
    const reloadReady = await waitFor("document.readyState === 'complete' && typeof ZivoPrep === 'object' && !!document.getElementById('prepResumeList') && document.querySelectorAll('#prepResumeList .prep-session-card').length >= 1", 12000);
    await ev("document.querySelector('#prepResumeList .prep-session-card button').click()");
    const resumed = await waitFor("ZivoPrep.state().roomOpen && !!document.getElementById('prepStem') && ZivoPrep.state().current && ZivoPrep.state().current.ord === 1 && ZivoMcqCoach.state().context && ZivoMcqCoach.state().context.qno === '02'", 12000);
    await pause(350);
    const resumedInfo = await ev("({ key: ZivoMcqCoach.state().threadKey, msgs: ZivoMcqCoach.state().messages.map(function (m) { return m.role + ':' + m.content.slice(0, 40); }), rows: document.querySelectorAll('#coachThread .coach-msg').length, threadText: document.getElementById('coachThread').textContent, ctx: ZivoMcqCoach.state().context })");
    check('Returning to Q.02 after a full page reload restores Q.02 chat history and never shows Q.01 history',
      reloadReady && resumed && resumedInfo.key === ('q:item:' + info2.item) && resumedInfo.msgs.length === 2 &&
      resumedInfo.msgs[0].indexOf('user:Q2 isolation check beta') === 0 && resumedInfo.rows === 2 &&
      /Q2 isolation check beta/.test(resumedInfo.threadText || '') && !/Q1 isolation check alpha/.test(resumedInfo.threadText || ''),
      resumedInfo);

    await ev("document.getElementById('coachNewBtn').click()");
    await pause(300);
    const afterNew = await ev("({ msgs: ZivoMcqCoach.state().messages.length, rows: document.querySelectorAll('#coachThread .coach-msg').length, welcome: !!document.getElementById('coachWelcome'), storedKeys: Object.keys((JSON.parse(localStorage.getItem('zivo-mcq-coach-v2') || '{}').threads) || {}) })");
    check('New clears only the current Q.02 thread while Q.01 history stays stored',
      afterNew.msgs === 0 && afterNew.rows === 0 && afterNew.welcome &&
      afterNew.storedKeys.indexOf('q:item:' + info2.item) < 0 && afterNew.storedKeys.indexOf('q:item:' + info1.item) >= 0,
      afterNew);

    // Legacy v1 chat migrates only to the question open at the time, not to the shelf.
    await ev("(() => { localStorage.removeItem('zivo-mcq-coach-v2'); localStorage.setItem('zivo-mcq-coach-v1', JSON.stringify({ v: 1, messages: [{ role: 'user', content: 'Legacy open-question message', ctx: 'Q.02 · topic' }, { role: 'assistant', content: 'Legacy reply' }] })); return true; })()");
    await send('Page.reload');
    await pause(1000);
    await waitFor("document.readyState === 'complete' && typeof ZivoMcqCoach === 'object' && !!document.getElementById('prepHome')", 12000);
    await pause(300);
    const migrated = await ev("({ legacy: localStorage.getItem('zivo-mcq-coach-v1'), v2: localStorage.getItem('zivo-mcq-coach-v2'), msgs: ZivoMcqCoach.state().messages.length, key: ZivoMcqCoach.state().threadKey })");
    check('Legacy single-thread v1 chat is discarded on the shelf instead of leaking into the desk or question threads',
      migrated.legacy === null && migrated.v2 === null && migrated.msgs === 0 && migrated.key === 'desk', migrated);

    const errs = errors.concat(consoleErrors).filter(x => !/favicon|ResizeObserver/.test(x));
    check('Zero browser console errors during the per-question thread flow', errs.length === 0, errs.slice(0, 5));
  } catch (e) {
    check('Per-question thread QA completed without harness errors', false, e && (e.stack || e.message) || String(e));
  } finally {
    cleanup();
    try { if (c) c.close(); } catch (e) {}
  }
  console.log('THREADS SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed');
  if (fail) console.log('FAILURES:\n' + failures.join('\n'));
  process.exit(fail ? 1 : 0);
})();
