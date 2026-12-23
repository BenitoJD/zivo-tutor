#!/usr/bin/env node
/* Chat rich-text rendering QA.
 * Deterministic mocked /api/chat turn (no LLM call) covering:
 *   - live reveal renders math immediately (no raw $...$ or TeX during reveal)
 *   - safe Markdown: heading, bold, inline code, lists, fenced code, table, quote, link, bare URL
 *   - raw HTML stays literal text; no XSS nodes
 *   - KaTeX math in reply, quiz question/options/feedback, flashcards, worked steps, code-review prompt
 *   - bare TeX converted to readable plain text; currency stays currency
 *   - Copy and Download study note are clean and rich (no raw TeX or Markdown markers)
 *   - history-style static render, SVG label conversion, learner bubble math
 *   - dark theme and 390 px mobile rich transcript have no page-level overflow and use solid fills
 * Requires Zivo (ZIVO_URL, default :8787) and Chrome CDP on :9222 (CDP_URL).
 */
const { connect } = require('./qa_lib.js');
const sleep = ms => new Promise(r => setTimeout(r, ms));
let pass = 0, fail = 0; const failures = [];
function check(name, ok, detail) {
  if (ok) { pass++; console.log('PASS  ' + name + (detail ? '  ' + String(detail).slice(0, 200) : '')); }
  else { fail++; failures.push(name + (detail ? ' - ' + String(detail).slice(0, 400) : '')); console.log('FAIL  ' + name + '  ' + String(detail || '').slice(0, 400)); }
}

const REPLY = [
  '# Photosynthesis',
  'Plants **convert** light, water and $6CO_2$ into sugar.',
  'The chemical shorthand is $6CO_2 + 6H_2O \\rightarrow C_6H_{12}O_6 + 6O_2$.',
  '',
  '- Light reactions in the thylakoid',
  '- Calvin cycle in the stroma',
  '',
  '1. Capture light',
  '2. Split water',
  '',
  'Use `ATP` and [Wikipedia](https://example.org/wiki).',
  '',
  '> Energy is stored in glucose.',
  '',
  '```python',
  'def f(x):',
  '    return x * 2  # $not math$',
  '```',
  '',
  '| Step | Site |',
  '| --- | --- |',
  '| Light | Thylakoid |',
  '| Calvin | Stroma |',
  '',
  '$$E = mc^2$$',
  '',
  'Raw HTML stays literal: <img src=x onerror="window.__xss=1"> and costs $5 and $10.',
  '',
  'Bare TeX: \\frac{m}{V} and \\rho_{ice}.'
].join('\n');

const QUIZ = {
  question: 'Which gas is used in photosynthesis, $6CO_2$?',
  options: ['Carbon dioxide $CO_2$', 'Oxygen $O_2$', 'Nitrogen $N_2$', 'Hydrogen $H_2$'],
  answer: 0,
  explanation: 'Plants take in $CO_2$ and release $O_2$.'
};
const BLOCKS = [
  { type: 'flashcards', title: 'Molecules', cards: [
    { front: 'What is $H_2O$?', back: 'Water, with density $\\rho$' },
    { front: 'What is $CO_2$?', back: 'Carbon dioxide' }
  ]},
  { type: 'worked', title: 'Speed', problem: 'Find the speed: $d = 100$, $t = 10$.', steps: [
    { title: 'Identify values', detail: 'distance and time', expr: '$d = 100, t = 10$' },
    { title: 'Divide', detail: 'speed = distance / time', expr: '$100 / 10 = 10$' }
  ], answer: { value: 10, unit: 'm/s', tolerance: 0.05 }, explanation: 'Speed is $10$ m/s.' },
  { type: 'codereview', title: 'Bug', language: 'Python', prompt: 'Fix the **buggy** line using $x$.', code: 'def last(items):\n    return items[len(items)]', line: 2, explanation: 'Index is out of range, so $x$ fails.', hint: 'Check indexes like $0..n-1$.' }
];

(async () => {
  const c = await connect({ out: '/tmp/zivo_render_qa' });
  try {
    try { await c.send('Network.setBypassServiceWorker', { bypass: true }); } catch (e) {}
    await c.ev("(async () => { try { const ks = await caches.keys(); await Promise.all(ks.map(k => caches.delete(k))); const rs = await navigator.serviceWorker.getRegistrations(); await Promise.all(rs.map(r => r.unregister())); } catch (e) {} return true; })()").catch(() => {});
    await c.load('light');
    await c.ev("(() => { window.__copied=null; window.__downloads=[]; try { Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:function(t){window.__copied=t;return Promise.resolve();}}}); } catch(e){} HTMLAnchorElement.prototype.click = function(){ if(this.download){window.__downloads.push({name:this.download,href:this.href}); return;} }; const of=window.fetch; window.fetch=function(url,opts){ const u=String(url); if(u.indexOf('/api/progress')===0) return Promise.resolve(new Response(JSON.stringify({ok:true,id:'mock',phase:'writing',thinking:'Check **consistency**: $x^2$ and `code`',thinking_chars:36,answer_chars:120,events:2,elapsed:0.3,done:false,effort:'max'}),{status:200,headers:{'Content-Type':'application/json'}})); if(u==='/api/quiz_answer') return Promise.resolve(new Response(JSON.stringify({ok:true,review_summary:null}),{status:200,headers:{'Content-Type':'application/json'}})); if(u==='/api/chat'){ return Promise.resolve(new Response(JSON.stringify({ok:true,session_id:'render-qa-1',assistant_message_id:811,session_title:'Photosynthesis',reply:" + JSON.stringify(REPLY) + ",quiz:" + JSON.stringify(QUIZ) + ",blocks:" + JSON.stringify(BLOCKS) + ",sources:[{n:1,title:'Wikipedia',url:'https://example.org/wiki',site:'example.org'}],diagram:null,diagram_job:null,audio_b64:null,reasoning_effort:'max',review_items:[]}),{status:200,headers:{'Content-Type':'application/json'}})); } return of.apply(this,arguments); }; })()");
    const ready = await c.waitFor("!!(window.katex && window.ZivoMath && window.ZivoRich && ZivoMath.available() && ZivoRich.version)", 6000);
    check('KaTeX, ZivoMath and ZivoRich are loaded locally', ready, await c.ev("JSON.stringify({katex:!!window.katex, math:!!window.ZivoMath, rich:!!window.ZivoRich, avail:window.ZivoMath && ZivoMath.available()})"));

    await c.ev("(() => { const i=document.getElementById('input'); i.value='Explain photosynthesis.'; i.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('sendBtn').click(); return true; })()");
    await c.waitFor("!!document.querySelector('#thread .msg.ai:not(.is-working)')", 8000);
    await sleep(220);
    const mid = await c.ev(`(() => { const t=document.querySelector('#thread .msg.ai:not(.is-working) .ai-text'); const s=t?t.textContent:''; return { katex: t?t.querySelectorAll('.katex').length:0, display: t?t.querySelectorAll('.katex-display').length:0, rawLeak: s.indexOf('$6CO')>=0 || s.includes('\\\\rightarrow') || s.includes('\\\\frac') || s.includes('\\\\rho'), rawTex: /\\\\frac|\\\\rho/.test(s), revealWords: document.querySelectorAll('#thread .msg.ai .reveal-word').length, block: t?t.querySelectorAll('.rt-h,.rt-list,.rt-code,.rt-table,.rt-quote').length:0 }; })()`);
    check('During live reveal math is typeset immediately (no raw $...$ or TeX) and markdown structure exists', mid.katex >= 2 && mid.display >= 1 && !mid.rawLeak && !mid.rawTex && mid.revealWords >= 20 && mid.block >= 5, JSON.stringify(mid));

    await c.ev("(() => { if (activeReveal && activeReveal.complete) activeReveal.complete(); return true; })()");
    await sleep(350);
    const fin = await c.ev(`(() => {
      const row=document.querySelector('#thread .msg.ai:not(.is-working)'); const t=row.querySelector('.ai-text'); const s=t.textContent;
      return {
        katex: t.querySelectorAll('.katex').length, display: t.querySelectorAll('.katex-display').length,
        h: t.querySelectorAll('.rt-h').length, lists: t.querySelectorAll('.rt-list').length, lis: t.querySelectorAll('.rt-li').length,
        code: t.querySelectorAll('.rt-code').length, codeText: (t.querySelector('.rt-code code')||{}).textContent || '',
        table: t.querySelectorAll('.rt-table').length, rows: t.querySelectorAll('.rt-table tbody tr').length,
        quote: t.querySelectorAll('.rt-quote').length, link: t.querySelectorAll('.rt-link').length,
        strong: t.querySelectorAll('strong').length, inlineCode: t.querySelectorAll('.rt-inline-code').length,
        rawLeak: s.indexOf('$6CO') >= 0 || s.includes('\\\\rightarrow') || s.includes('\\\\frac') || s.includes('\\\\rho'),
        rawMarkdown: s.indexOf('**convert**') >= 0 || s.indexOf(String.fromCharCode(96) + 'ATP' + String.fromCharCode(96)) >= 0 || s.indexOf('| --- |') >= 0,
        xss: window.__xss, imgs: t.querySelectorAll('img').length, rawHtmlLiteral: s.includes('<img src=x'),
        currency: s.includes('$5 and $10'), bareTexPlain: s.includes('m/V') && s.includes('ρ_ice'),
        quizOptions: row.querySelectorAll('.quiz-option').length, optionKatex: row.querySelectorAll('.quiz-option .katex').length,
        quizQKatex: row.querySelectorAll('.quiz-question .katex').length,
        fcKatex: row.querySelectorAll('.lb-fc-text .katex').length,
        crPromptKatex: row.querySelectorAll('.cr-prompt .katex').length,
        sources: row.querySelectorAll('.sources-toggle').length,
        gate: row.querySelector('.reply-actions').classList.contains('reveal-gate')
      };
    })()`);
    check('Completed reply renders markdown + math correctly and safely',
      fin.katex >= 3 && fin.display >= 1 && fin.h === 1 && fin.lists === 2 && fin.lis === 4 && fin.code === 1 && /return x \* 2/.test(fin.codeText) &&
      fin.table === 1 && fin.rows === 2 && fin.quote === 1 && fin.link === 1 && fin.strong === 1 && fin.inlineCode === 1 &&
      !fin.rawLeak && !fin.rawMarkdown && fin.xss === undefined && fin.imgs === 0 && fin.rawHtmlLiteral === true &&
      fin.currency === true && fin.bareTexPlain === true && fin.gate === false, JSON.stringify(fin));

    await c.ev("(() => { const b=document.querySelector('#thread .msg.ai .pr-worked-step'); b.click(); b.click(); return true; })()");
    await sleep(220);
    const exK = await c.ev("(() => { const els=[...document.querySelectorAll('#thread .msg.ai .pr-step-expr')]; return { katex:els.reduce((n,e)=>n+e.querySelectorAll('.katex').length,0), text:els.map(e=>e.textContent).join(' | ') }; })()");
    check('Quiz options, question and flashcards/worked/codereview fields typeset math',
      fin.quizOptions === 4 && fin.optionKatex >= 4 && fin.quizQKatex >= 1 && fin.fcKatex >= 1 && exK.katex >= 2 && !/\$|\\/.test(exK.text) && fin.crPromptKatex >= 1 && fin.sources === 1,
      JSON.stringify({ opts: fin.quizOptions, optK: fin.optionKatex, qK: fin.quizQKatex, fc: fin.fcKatex, ex: exK.katex, cr: fin.crPromptKatex }));

    await c.ev("document.querySelector('#thread .msg.ai .lb-fc-card').click()");
    await sleep(180);
    const fc = await c.ev("(() => { const row=document.querySelector('#thread .msg.ai'); const card=row.querySelector('.lb-fc-card'); return { back: row.querySelector('.lb-fc-text').textContent, katex: row.querySelectorAll('.lb-fc-text .katex').length, isBack: card.classList.contains('is-back') }; })()");
    check('Flashcard flip re-renders math on the answer side', fc.isBack && fc.katex >= 1 && !/\$|\\/.test(fc.back) && /Water/.test(fc.back), JSON.stringify(fc));

    await c.ev("document.querySelector('#thread .msg.ai .quiz-option:nth-child(2)').click()");
    await sleep(250);
    const qz = await c.ev("(() => { const q=document.querySelector('#thread .msg.ai .quiz'); return { answered: q.classList.contains('answered'), fb: q.querySelector('.quiz-feedback').textContent, fbKatex: q.querySelectorAll('.quiz-feedback .katex').length, aria: q.querySelector('.quiz-option').getAttribute('aria-label') }; })()");
    check('Quiz feedback and option math render; aria-label is plain readable', qz.answered && qz.fbKatex >= 1 && !/\$|\\/.test(qz.fb) && !/\$|\\/.test(qz.aria || ''), JSON.stringify(qz));

    await c.ev("document.querySelector('#thread .msg.ai .reply-copy').click()");
    await c.waitFor("typeof window.__copied === 'string'", 2500);
    const copied = await c.ev('window.__copied');
    check('Copy is clean readable text (no raw TeX or Markdown markers)',
      typeof copied === 'string' && copied.includes('Photosynthesis') && copied.includes('6CO₂') && copied.includes('→') && copied.includes('m/V') &&
      copied.includes('$5 and $10') && !copied.includes('$6CO') && !copied.includes('\\rightarrow') && !copied.includes('**convert**') && !copied.includes('`ATP`') && !copied.includes('\\frac') && /- Light reactions/.test(copied), (copied || '').slice(0, 180));

    await c.ev("document.querySelector('#thread .msg.ai .reply-download').click()");
    await c.waitFor("window.__downloads.length === 1", 2500);
    const html = await c.ev("(async () => { const d=window.__downloads[0]; if(!d) return ''; return await (await fetch(d.href)).text(); })()");
    const styleBlock = (html.match(/<style>[\s\S]*?<\/style>/) || [''])[0];
    const hasForbidden = /gradient|box-shadow|drop-shadow|backdrop-filter|filter\s*:/i.test(styleBlock);
    check('Downloaded study note is rich, self-contained and not raw TeX',
      html.includes('rt-code') && html.includes('rt-table') && html.includes('6CO₂') && !html.includes('$6CO_2') && !html.includes('\\rightarrow') && html.includes('&lt;img src=x') && !hasForbidden,
      JSON.stringify({ len: html.length, rawTex: html.includes('\\rightarrow'), forbidden: hasForbidden }));

    const extra = await c.ev(`(() => {
      const host=document.createElement('div'); host.className='render-extra-probe';
      const d=document.createElement('div'); host.appendChild(d); const rr=ZivoRich.renderInto(d, ${JSON.stringify(REPLY)}, {autolink:true});
      const svg=sanitizeSvg('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"><text x="4" y="24">$x^2$ and $CO_2$</text></svg>');
      const svgText=svg?svg.textContent:'';
      const flow=lbFlowchartSvg({title:'$x^2$ flow',nodes:[{id:'a',label:'$x^2$ start',kind:'start'},{id:'b',label:'$y_2$ end',kind:'end'}],edges:[{from:'a',to:'b',label:'$\\rho$'}]});
      const ub=addUser('Solve $2x + 3 = 11$ please');
      document.body.appendChild(host);
      const out={rich:rr.rich, katex:d.querySelectorAll('.katex').length, raw:d.textContent.indexOf('$6CO')>=0 || d.textContent.includes('\\\\rightarrow'), tables:d.querySelectorAll('.rt-table').length, xss:window.__xss, svgText:svgText, svgRaw:/\\$|\\\\/.test(svgText), flowRaw:/\\$|\\\\/.test(flow), flowShape:/lb-arrow/.test(flow), userKatex:ub.querySelectorAll('.bubble .katex').length, userText:ub.querySelector('.bubble').textContent, userRaw:/\\$/.test(ub.querySelector('.bubble').textContent)};
      host.remove(); ub.remove(); return out;
    })()`);
    check('Static rich render, SVG labels and learner bubble math are clean', extra.rich === true && extra.katex >= 3 && !extra.raw && extra.tables === 1 && extra.xss === undefined && extra.svgText.includes('x²') && !extra.svgRaw && !extra.flowRaw && extra.flowShape && extra.userKatex >= 1 && !extra.userRaw, JSON.stringify(extra));

    // Dark + 390 px rich transcript checks via direct history render
    await c.load('dark');
    await c.ev("(() => { window.matchMedia && 0; const row=document.querySelector('#thread'); addAssistant(" + JSON.stringify(REPLY) + ", null, '', " + JSON.stringify(QUIZ) + ", null, null, { history: true, messageId: 900, sessionId: 'render-qa-mobile', blocks: " + JSON.stringify(BLOCKS) + ", sources: [{n:1,title:'Wikipedia',url:'https://example.org/wiki',site:'example.org'}] }); return true; })()");
    await c.viewport(390, 844, true, 2);
    await sleep(300);
    const dark = await c.ev(`(() => {
      const row=document.querySelector('#thread .msg.ai'); const t=row.querySelector('.ai-text'); const code=t.querySelector('.rt-code'); const table=t.querySelector('.rt-table-wrap');
      const cs=getComputedStyle(t); const ccs=code?getComputedStyle(code):null; const tcs=table?getComputedStyle(table):null;
      const svg=t.querySelector('svg');
      return { color:cs.color, codeBg:ccs?ccs.backgroundColor:null, codeBorder:ccs?ccs.borderTopColor:null, tableOverflow:tcs?tcs.overflowX:null,
        katexColor:getComputedStyle(t.querySelector('.katex')).color, sw:document.documentElement.scrollWidth, vw:innerWidth,
        bodyBg:getComputedStyle(document.body).backgroundColor, tableRight:Math.round(table.getBoundingClientRect().right),
        codeRight:Math.round(code.getBoundingClientRect().right), img:getComputedStyle(code).backgroundImage, shadow:getComputedStyle(code).boxShadow };
    })()`);
    check('Dark 390 px rich reply: readable palette, flat code/table surfaces, no page overflow',
      dark.color === 'rgb(238, 241, 248)' && dark.codeBg === 'rgb(17, 20, 27)' && dark.codeBorder === 'rgb(38, 44, 58)' && dark.tableOverflow === 'auto' &&
      dark.sw <= 390 && dark.img === 'none' && dark.shadow === 'none' && dark.tableRight <= 391 && dark.codeRight <= 391, JSON.stringify(dark));

    check('Working trace strips markdown/TeX from reasoning', await c.ev("(() => { const s=document.querySelector('.work-stream'); return !s || !/\\*\\*|\\$/.test(s.textContent); })()"), '');
    check('No uncaught runtime errors during rich render flow', c.errors.length === 0, JSON.stringify(c.errors.slice(0, 3)));
    check('No failed same-origin requests', c.netFail.length === 0, JSON.stringify(c.netFail.slice(0, 3)));
    await c.shot('render-rich-dark-390');
  } catch (e) {
    fail++; console.log('FAIL  exception: ' + (e && e.stack || e));
  } finally {
    c.close();
  }
  console.log('\nRENDER SUMMARY: ' + pass + '/' + (pass + fail) + ' checks passed; screenshots=/tmp/zivo_render_qa');
  if (fail) console.log(failures.join('\n'));
  process.exit(fail ? 1 : 0);
})();
