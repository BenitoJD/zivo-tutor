#!/usr/bin/env node
// Headless Chrome QA for web/features/agi_verify.js (6 verification domains, Signed Proofs and daily-loop nav).
// Usage: ZIVO_URL=http://127.0.0.1:8787 CDP_URL=http://127.0.0.1:9222 node qa_agi_verify.js
const { connect } = require('./qa_lib');

(async () => {
  const c = await connect({ out: '/tmp/zivo_agi_verify_qa', w: 1440, h: 900 });
  const results = [];
  const check = (name, ok, detail) => {
    results.push({ name, ok: !!ok, detail: detail || '' });
    if (!ok) console.log('FAIL:', name, detail || '');
  };
  try {
    await c.load('light');
    const ready = await c.waitFor('typeof window.ZivoAgiVerify === "object"', 8000);
    check('module loaded', ready);

    const hasLaunchers = await c.ev('!!document.querySelector("#zavLaunchVerify") && !!document.querySelector("#zavLaunchProofs")');
    check('review room launchers mounted', hasLaunchers);

    const loopNav = await c.ev('Array.from(document.querySelectorAll("#zavDailyLoop .zav-loop-btn")).map(b => b.textContent)');
    check('daily loop navigation has Learn, Check the AI, Defend out loud and Review',
      loopNav.join('|') === 'Learn|Check the AI|Defend out loud|Review before you forget', loopNav.join('|'));
    const focusDefault = await c.ev('document.body.classList.contains("zivo-focus-loop")');
    check('daily loop focus is on by default to hide secondary chrome', focusDefault);

    const launcher = await c.ev('(() => { const b = document.querySelector("#sideNavToolsBtn"); if (!b) return null; const r = b.getBoundingClientRect(); const cs = getComputedStyle(b); return { display: cs.display, visibility: cs.visibility, h: Math.round(r.height), w: Math.round(r.width), label: String(b.textContent || "").trim() }; })()');
    check('All tools launcher is visible by default in Daily loop focus', launcher && launcher.display !== 'none' && launcher.visibility !== 'hidden' && launcher.h >= 28 && launcher.w >= 120 && /All tools/.test(launcher.label || ''), JSON.stringify(launcher));

    await c.ev('window.ZivoAgiVerify.open("verify")');
    const domReady = await c.waitFor('document.querySelectorAll(".zav-domains .zav-chip").length === 6', 8000);
    check('all 6 verification domain chips rendered', domReady);

    const domainLabels = await c.ev('Array.from(document.querySelectorAll(".zav-domains .zav-chip")).map(b => b.textContent)');
    check('domain labels present', domainLabels.length === 6, domainLabels.join(', '));

    // Switch to chart_data, mark unit 3, choose Has a flaw, explain, submit
    await c.ev('Array.from(document.querySelectorAll(".zav-domains .zav-chip")).find(b => /Chart/i.test(b.textContent)).click()');
    await c.waitFor('document.querySelectorAll(".zav-unit").length >= 2', 5000);
    await c.ev('document.querySelectorAll(".zav-unit")[2].click()');
    await c.ev('Array.from(document.querySelectorAll(".zav-row .zav-chip")).find(b => b.textContent === "Has a flaw").click()');
    await c.ev('var ta = document.querySelector(".zav-textarea"); ta.value = "Going from 10% to 15% is a 50% relative increase not 5%, confusing percentage points with relative percent change."; ta.dispatchEvent(new Event("input"));');
    await c.ev('document.querySelector(".zav-btn-primary").click()');
    const fbOk = await c.waitFor('!!document.querySelector(".zav-feedback")', 5000);
    const fbText = fbOk ? await c.ev('document.querySelector(".zav-feedback").textContent') : '';
    check('chart_data solved with numeric_recompute oracle', fbOk && /Verified correct/.test(fbText) && /numeric_recompute/.test(fbText), fbText.slice(0, 140));

    // Switch to Signed Proofs tab
    await c.ev('window.ZivoAgiVerify.open("proofs")');
    const chainOk = await c.waitFor('/Attempt hash chain:/.test(document.querySelector(".zav-panel").textContent)', 5000);
    check('signed proofs tab shows attempt chain status', chainOk);

    // Switch to Audit AI output tab, select Math derivation, and run a real zero-LLM SymPy audit
    await c.ev('window.ZivoAgiVerify.open("audit")');
    await c.waitFor('document.querySelectorAll(".zav-domains .zav-chip").length === 6', 5000);
    await c.ev('Array.from(document.querySelectorAll(".zav-domains .zav-chip")).find(b => /Math/i.test(b.textContent)).click()');
    await c.waitFor('document.querySelectorAll(".zav-textarea").length === 2', 5000);
    await c.ev('var tas = document.querySelectorAll(".zav-textarea"); tas[1].value = "2*(x + 3)\\n2*x + 3"; tas[1].dispatchEvent(new Event("input"));');
    await c.ev('document.querySelector(".zav-btn-primary").click()');
    const audOk = await c.waitFor('!!document.querySelector(".zav-feedback") && /Issue detected/.test(document.querySelector(".zav-feedback").textContent) && /sympy/.test(document.querySelector(".zav-feedback").textContent)', 5000);
    check('audit tab catches broken math step via SymPy', audOk);

    // Switch to Daily Loop tab
    await c.ev('window.ZivoAgiVerify.open("daily")');
    const dailyOk = await c.waitFor('/1\\. Learn/.test(document.querySelector(".zav-panel").textContent) && /2\\. Check the AI/.test(document.querySelector(".zav-panel").textContent) && /3\\. Defend out loud/.test(document.querySelector(".zav-panel").textContent) && /4\\. Review before you forget/.test(document.querySelector(".zav-panel").textContent)', 5000);
    check('daily loop tab renders 4-step loop', dailyOk);

    // Responsive 390px dark check
    await c.viewport(390, 844, true, 2);
    await c.ev('document.documentElement.dataset.theme = "dark"');
    const overflow = await c.ev('document.documentElement.scrollWidth > window.innerWidth + 2');
    check('390px dark mode has no horizontal overflow', !overflow);

    await c.ev('window.ZivoAgiVerify.close()');
    check('modal closes cleanly', !(await c.ev('window.ZivoAgiVerify.isOpen()')));
    check('zero runtime exceptions', c.errors.length === 0, c.errors.join(' | '));
  } finally {
    c.close();
  }
  const passed = results.filter(r => r.ok).length;
  console.log(`QA SUMMARY: ${passed}/${results.length} passed`);
  if (passed !== results.length) process.exit(1);
})();
