/* Zivo Check-the-AI panel: Code Sense option drills by default plus the
   domain sample cards, pasted-output audit and Proofs tab.
   Exposes window.ZivoAgiVerify = { open(tab?), close(), isOpen() }.
   Shortcut: Alt+V opens the panel. No em/en dashes. */
(function () {
  "use strict";

  var state = {
    tab: "check",
    mode: "sample",
    domain: "code",
    domains: [],
    cards: [],
    cardIdx: 0,
    verdict: "",
    confidence: "",
    marked: [],
    explanation: "",
    result: null,
    proofs: [],
    chain: null,
    auditText: "",
    auditSource: "",
    auditResult: null,
    error: ""
  };

  var DRILL_COUNT = 5;
  var DRILL_LANGS = ["mix", "Python", "JavaScript", "SQL"];
  var DRILL_LEVELS = ["mix", "intro", "core", "stretch"];
  var DRILL_LEVEL_LABELS = { mix: "Any level", intro: "Starter", core: "Standard", stretch: "Challenge" };
  var QUESTION_LABELS = {
    verdict: "Review verdict",
    root_cause: "Root cause",
    failing_input: "Failing input",
    minimal_fix: "Smallest safe fix",
    bug_or_nit: "Bug or nit"
  };
  var drill = {
    active: false, loading: false, error: "", cards: [], idx: 0, results: [],
    item: null, progress: null, lang: "mix", level: "mix", seq: 0,
    summary: false, reviewMode: false, started: 0
  };
  var overlay = null;
  var lastFocus = null;

  function isEmbedded() {
    return !!(document.body && document.body.getAttribute("data-surface") === "code-sense");
  }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === "text") node.textContent = attrs[k];
        else if (k === "class") node.className = attrs[k];
        else if (k.indexOf("on") === 0 && typeof attrs[k] === "function") node.addEventListener(k.slice(2), attrs[k]);
        else if (attrs[k] !== null && attrs[k] !== undefined) node.setAttribute(k, String(attrs[k]));
      });
    }
    (children || []).forEach(function (c) {
      if (c) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return node;
  }

  function api(url, opts) {
    return fetch(url, Object.assign({ credentials: "same-origin" }, opts || {})).then(function (r) {
      return r.json().then(function (body) {
        if (!r.ok) throw new Error((body && body.error) || ("HTTP " + r.status));
        return body;
      });
    });
  }

  function ensureOverlay() {
    if (overlay) return overlay;
    overlay = el("div", {
      class: "zav-overlay",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "Check the AI",
      hidden: "hidden"
    });
    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay && !isEmbedded()) close();
    });
    var mount = isEmbedded() ? (document.getElementById("codeSenseApp") || document.body) : document.body;
    mount.appendChild(overlay);
    return overlay;
  }

  function loadSchemaAndDeck(domain) {
    if (String(domain || "").toLowerCase() === "code") {
      loadDrill();
      return Promise.resolve();
    }
    state.error = "";
    state.result = null;
    state.verdict = "";
    state.confidence = "";
    state.marked = [];
    state.explanation = "";
    var p = state.domains.length
      ? Promise.resolve()
      : api("/api/learning/verify_schema").then(function (d) {
          state.domains = (d.schema && d.schema.domains) || [];
        });
    return p.then(function () {
      state.domain = domain || state.domain || "code";
      if (state.domain === "code") { loadDrill(); return null; }
      return api("/api/learning/verify_deck?domain=" + encodeURIComponent(state.domain));
    }).then(function (d) {
      if (!d) return;
      state.cards = d.cards || [];
      state.cardIdx = 0;
      render();
    }).catch(function (err) {
      state.error = String(err.message || err);
      render();
    });
  }

  function loadProofs() {
    state.error = "";
    return Promise.all([
      api("/api/proofs").catch(function () { return { proofs: [] }; }),
      api("/api/proofs/chain").catch(function () { return null; })
    ]).then(function (res) {
      state.proofs = res[0].proofs || [];
      state.chain = res[1];
      render();
    }).catch(function (err) {
      state.error = String(err.message || err);
      render();
    });
  }

  function submitCheck() {
    var card = state.cards[state.cardIdx];
    if (!card) return;
    if (!state.verdict) {
      state.error = "Choose Looks right or Has a flaw first.";
      render();
      return;
    }
    state.error = "";
    var payload = {
      domain: state.domain,
      fp: card.fp || "",
      card_index: state.cardIdx,
      action: "check",
      verdict_choice: state.verdict,
      marked_units: state.marked.slice(),
      explanation: state.explanation
    };
    if (state.confidence) payload.confidence = state.confidence;
    api("/api/learning/verify_check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      state.result = res;
      render();
    }).catch(function (err) {
      state.error = String(err.message || err);
      render();
    });
  }

  function shareProof(proofId, level, outNode) {
    api("/api/proofs/" + encodeURIComponent(proofId) + "/share", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ disclosure_level: level, expires_days: 90 })
    }).then(function (res) {
      var fullUrl = window.location.origin + (res.share && res.share.url ? res.share.url : "");
      outNode.textContent = "Verification link ready: " + fullUrl;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(fullUrl).catch(function () {});
      }
    }).catch(function (err) {
      outNode.textContent = "Could not create link: " + (err.message || err);
    });
  }

  function renderContext(card) {
    var ctx = card.source_context;
    if (!ctx) return null;
    if (ctx.passage) {
      return el("div", { class: "zav-context" }, [
        el("strong", { text: (ctx.source_label || "Source") + ": " }),
        ctx.passage
      ]);
    }
    if (Array.isArray(ctx.series)) {
      var lines = ctx.series.map(function (r) {
        return r.label + ": " + r.value + (ctx.unit ? " " + ctx.unit : "");
      }).join(" | ");
      return el("div", { class: "zav-context" }, [
        el("strong", { text: (ctx.source_label || "Data series") + ": " }),
        el("span", { class: "zav-code", text: lines })
      ]);
    }
    if (ctx.allowed_tools) {
      var names = Object.keys(ctx.allowed_tools).join(", ");
      return el("div", { class: "zav-context" }, [
        el("strong", { text: "Allowed tools: " }),
        el("span", { class: "zav-code", text: names }),
        ctx.granted_scopes ? " | Scopes: " + ctx.granted_scopes.join(", ") : ""
      ]);
    }
    if (ctx.language || ctx.document_type) {
      return el("div", { class: "zav-context", text: (ctx.language || ctx.document_type) });
    }
    return null;
  }

  // ---------------------------------------------------------------------
  // Code Sense: curated option drill
  // ---------------------------------------------------------------------
  var FAMILY_LABELS = {
    boundary: "Boundaries",
    null_type: "Null and types",
    control_logic: "Control logic",
    data_state: "Data and state",
    runtime_env: "Runtime environment",
    numeric_text: "Numbers and text",
    api_contract: "API contract",
    security: "Security",
    none: "Sound code",
    review_only: "Review only"
  };
  var FALLBACK_DOMAINS = [
    { domain: "code", label: "Code Sense" },
    { domain: "claim_citation", label: "Claim and citation check" },
    { domain: "math_derivation", label: "Math derivation check" },
    { domain: "chart_data", label: "Chart and data check" },
    { domain: "contract_policy", label: "Contract and policy check" },
    { domain: "agent_output", label: "Agent plan and trace check" }
  ];

  function drillLoadPrefs() {
    try {
      var l = window.localStorage.getItem("zivo-code-sense-lang");
      var lv = window.localStorage.getItem("zivo-code-sense-level");
      if (l && DRILL_LANGS.indexOf(l) >= 0) drill.lang = l;
      if (lv && DRILL_LEVELS.indexOf(lv) >= 0) drill.level = lv;
    } catch (e) {}
  }

  function drillSavePrefs() {
    try {
      window.localStorage.setItem("zivo-code-sense-lang", drill.lang);
      window.localStorage.setItem("zivo-code-sense-level", drill.level);
    } catch (e) {}
  }

  function drillResetItem() {
    drill.item = {
      selected: "", confidence: "", state: null, attempted: [], feedback: null,
      card: null, done: false, hadWrong: false, hintShown: false, reported: false,
      busy: false, reportBusy: false, error: ""
    };
  }

  function focusAfterRender(selector) {
    setTimeout(function () {
      if (!isOpen() || !overlay) return;
      try {
        var node = overlay.querySelector(selector);
        if (node && node.focus) node.focus({ preventScroll: true });
      } catch (e) {}
    }, 0);
  }

  function ensureDomains() {
    if (state.domains.length) return Promise.resolve();
    return api("/api/learning/verify_schema").then(function (d) {
      state.domains = (d && d.schema && d.schema.domains) || [];
    }).catch(function () {});
  }

  function loadDrill() {
    drill.seq += 1;
    var seq = drill.seq;
    drill.active = true;
    drill.loading = true;
    drill.error = "";
    drill.cards = [];
    drill.idx = 0;
    drill.results = [];
    drill.summary = false;
    drill.reviewMode = false;
    state.domain = "code";
    state.mode = "sample";
    drillResetItem();
    render();
    var q = "domain=code&drill=1&count=" + DRILL_COUNT;
    if (drill.lang !== "mix") q += "&lang=" + encodeURIComponent(drill.lang);
    if (drill.level !== "mix") q += "&difficulty=" + encodeURIComponent(drill.level);
    ensureDomains().then(function () {
      return api("/api/learning/verify_deck?" + q);
    }).then(function (d) {
      if (seq !== drill.seq) return;
      drill.loading = false;
      drill.cards = (d && Array.isArray(d.cards)) ? d.cards : [];
      drill.progress = (d && d.progress) || drill.progress || null;
      drill.started = Date.now();
      if (!drill.cards.length) {
        drill.error = "No Code Sense cards match that language and level. Try Any level or mix.";
      }
      drillResetItem();
      render();
      if (drill.cards.length) focusAfterRender(".zav-option-input:not(:disabled)");
    }).catch(function (err) {
      if (seq !== drill.seq) return;
      drill.loading = false;
      drill.error = String((err && err.message) || err || "Could not load Code Sense.");
      render();
    });
  }

  function renderDrillDomainBar(panel) {
    var list = state.domains.length ? state.domains : FALLBACK_DOMAINS;
    var bar = el("div", { class: "zav-domains", role: "group", "aria-label": "Verification domain" });
    list.forEach(function (d) {
      var btn = el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.domain === d.domain ? "true" : "false",
        text: d.label || d.domain
      });
      btn.addEventListener("click", function () {
        if (drill.item && (drill.item.busy || drill.item.reportBusy)) return;
        state.mode = "sample";
        if (d.domain === "code") {
          state.domain = "code";
          loadDrill();
        } else {
          drill.seq += 1;
          drill.active = false;
          drill.loading = false;
          state.domain = d.domain;
          loadSchemaAndDeck(d.domain);
        }
      });
      bar.appendChild(btn);
    });
    panel.appendChild(bar);
  }

  function renderDrillToolbar() {
    var wrap = el("div", { class: "zav-drill-toolbar" });
    var disabled = !!(drill.loading || (drill.item && (drill.item.busy || drill.item.reportBusy)));
    function selectControl(label, value, values, labels, onChange) {
      var sel = el("select", { class: "zav-select", "aria-label": label });
      values.forEach(function (v) {
        var opt = el("option", { value: v, text: labels[v] || v });
        if (v === value) opt.selected = true;
        sel.appendChild(opt);
      });
      sel.value = value;
      sel.disabled = disabled;
      sel.addEventListener("change", function () { onChange(sel.value); });
      return el("label", { class: "zav-select-wrap" }, [
        el("span", { class: "zav-select-label", text: label }), sel
      ]);
    }
    wrap.appendChild(selectControl("Language", drill.lang, DRILL_LANGS,
      { mix: "Mix", Python: "Python", JavaScript: "JavaScript", SQL: "SQL" },
      function (v) { drill.lang = v; drillSavePrefs(); loadDrill(); }));
    wrap.appendChild(selectControl("Level", drill.level, DRILL_LEVELS, DRILL_LEVEL_LABELS,
      function (v) { drill.level = v; drillSavePrefs(); loadDrill(); }));
    wrap.appendChild(el("span", { class: "zav-drill-count", text: DRILL_COUNT + " snippets, no timer" }));
    return wrap;
  }

  function renderDrillCode(card) {
    var panel = el("div", { class: "zav-code-panel", role: "group", "aria-label": "Line-numbered code snippet" });
    var lines = String(card.code || "").split("\n");
    lines.forEach(function (line, i) {
      panel.appendChild(el("div", { class: "zav-code-line" }, [
        el("span", { class: "zav-ln", "aria-hidden": "true", text: String(i + 1) }),
        el("span", { class: "zav-lc", text: line || " " })
      ]));
    });
    return panel;
  }

  function optionById(card, oid) {
    var opts = (card && Array.isArray(card.options)) ? card.options : [];
    for (var i = 0; i < opts.length; i++) if (opts[i].id === oid) return opts[i];
    return null;
  }

  function drillSyncSelection() {
    if (!overlay) return;
    var labels = overlay.querySelectorAll(".zav-option");
    for (var i = 0; i < labels.length; i++) {
      var inp = labels[i].querySelector("input");
      if (inp) labels[i].classList.toggle("is-selected", !!inp.checked);
    }
    var item = drill.item || {};
    var btn = overlay.querySelector("#zavCheckBtn");
    if (btn) btn.disabled = !(item.selected && !item.busy);
    var err = overlay.querySelector("#zavDrillError");
    if (err && !item.error) { err.hidden = true; err.textContent = ""; }
  }

  function drillAnswer(action) {
    var item = drill.item;
    var card = drill.cards[drill.idx];
    if (!item || !card || item.busy || item.done) return;
    if (action === "check") {
      if (!item.selected) { item.error = "Choose an option first."; render(); focusAfterRender("#zavDrillError"); return; }
      if (item.attempted.indexOf(item.selected) >= 0) {
        item.error = "That option was already tried. Pick another option.";
        render();
        focusAfterRender("#zavDrillError");
        return;
      }
    }
    item.busy = true;
    item.error = "";
    var seq = drill.seq;
    var fp = card.fp;
    var payload = { domain: "code", fp: fp, action: action };
    if (action === "check") payload.option_choice = item.selected;
    if (item.confidence) payload.confidence = item.confidence;
    if (item.state) payload.prev_state = item.state;
    render();
    api("/api/learning/verify_check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      if (seq !== drill.seq || !drill.cards[drill.idx] || drill.cards[drill.idx].fp !== fp) return;
      if (!res || !res.state) throw new Error("Unexpected check response.");
      item.busy = false;
      item.state = res.state;
      if (res.progress) drill.progress = res.progress;
      if (res.state.status === "solved" || res.state.status === "revealed") {
        item.done = true;
        item.card = res.card || card;
        item.feedback = null;
        var attempts = Number(res.state.attempts || 1);
        var firstOk = res.state.status === "solved" && !item.hadWrong && attempts === 1;
        var idx = drill.idx;
        drill.results = drill.results.filter(function (r) { return r.idx !== idx; });
        drill.results.push({
          idx: idx,
          first_attempt_correct: firstOk,
          status: res.state.status,
          answer: res.card && res.card.answer,
          verdict: res.card && res.card.verdict,
          defect_family: res.card && res.card.defect_family,
          title: card.title,
          chosen: res.state.option_choice || "",
          attempts: attempts,
          confidence: item.confidence || res.state.confidence || "",
          explanation: (res.card && res.card.explanation) || "",
          revealed: res.state.status === "revealed",
          had_wrong: !!item.hadWrong
        });
      } else {
        item.hadWrong = true;
        item.attempted = Array.isArray(res.state.option_choices) ? res.state.option_choices.slice() : [];
        if (res.state.option_choice && item.attempted.indexOf(res.state.option_choice) < 0) {
          item.attempted.push(res.state.option_choice);
        }
        item.feedback = (res.card && res.card.feedback) ? res.card.feedback : null;
        item.selected = "";
      }
      render();
      focusAfterRender("#zavFeedbackTitle");
    }).catch(function (err) {
      if (seq !== drill.seq || !drill.cards[drill.idx] || drill.cards[drill.idx].fp !== fp) return;
      item.busy = false;
      item.error = String((err && err.message) || err || "Could not check that answer.");
      render();
      focusAfterRender("#zavDrillError");
    });
  }

  function drillReport() {
    var item = drill.item;
    var card = drill.cards[drill.idx];
    if (!item || !card || item.reportBusy || item.reported) return;
    item.reportBusy = true;
    item.error = "";
    var seq = drill.seq;
    var fp = card.fp;
    var payload = { domain: "code", fp: fp, action: "report" };
    if (item.state) payload.prev_state = item.state;
    render();
    api("/api/learning/verify_check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      if (seq !== drill.seq || !drill.cards[drill.idx] || drill.cards[drill.idx].fp !== fp) return;
      item.reportBusy = false;
      item.reported = true;
      if (res && res.state) item.state = res.state;
      if (res && res.progress) drill.progress = res.progress;
      render();
      focusAfterRender("#zavReportNote");
    }).catch(function (err) {
      if (seq !== drill.seq || !drill.cards[drill.idx] || drill.cards[drill.idx].fp !== fp) return;
      item.reportBusy = false;
      item.error = String((err && err.message) || err || "Could not report this item.");
      render();
      focusAfterRender("#zavDrillError");
    });
  }

  function drillNext() {
    if (!drill.item || drill.item.busy) return;
    if (drill.idx + 1 < drill.cards.length) {
      drill.idx += 1;
      drillResetItem();
      render();
      focusAfterRender("#zavQuestionTitle");
    } else {
      drill.summary = true;
      drillResetItem();
      render();
      focusAfterRender("#zavSummaryTitle");
    }
  }

  function startReviewMisses() {
    var missed = [];
    drill.results.forEach(function (r) {
      if (r.first_attempt_correct) return;
      var card = drill.cards[r.idx];
      if (card && missed.indexOf(card) < 0) missed.push(card);
    });
    if (!missed.length) return;
    drill.cards = missed;
    drill.idx = 0;
    drill.results = [];
    drill.summary = false;
    drill.reviewMode = true;
    drillResetItem();
    render();
    focusAfterRender(".zav-option-input:not(:disabled)");
  }

  function renderDrillFeedback(panel, doneCard, item) {
    var state = item.state || {};
    var done = !!(item.done && doneCard);
    var wrongOpen = !done && state.status === "wrong";
    if (!done && !wrongOpen) return;
    var fb = el("div", {
      class: "zav-feedback " + (done ? (state.status === "solved" ? "is-correct" : "is-revealed") : "is-wrong"),
      role: "status", "aria-live": "polite"
    });
    var title = done
      ? (state.status === "solved" ? (item.hadWrong ? "Correct on retry" : "Correct") : "Answer revealed")
      : "Not quite";
    fb.appendChild(el("strong", { id: "zavFeedbackTitle", class: "zav-feedback-title", tabindex: "-1", text: title }));
    if (!done) {
      var picked = optionById(item.card, state.option_choice) || optionById(drill.cards[drill.idx], state.option_choice);
      if (picked) {
        fb.appendChild(el("p", { class: "zav-feedback-pick" }, [
          el("span", { text: "You picked " + picked.id + ": " }),
          el("span", { class: picked.mono ? "zav-mono" : "", text: picked.text })
        ]));
      }
      var why = item.feedback && item.feedback.why ? item.feedback.why : "That option does not match the code and the contract.";
      fb.appendChild(el("p", { text: why }));
      fb.appendChild(el("p", { class: "zav-muted", text: "That option is out. Pick another option, or show the answer." }));
      panel.appendChild(fb);
      return;
    }
    if (state.status === "solved" && item.hadWrong) {
      fb.appendChild(el("p", { class: "zav-feedback-pick", text: "You got there after " + (state.attempts || 2) + " attempts." }));
    } else if (state.status === "revealed") {
      fb.appendChild(el("p", { class: "zav-feedback-pick", text: "The correct option is highlighted below. This is not counted as a first-try catch." }));
    }
    if (doneCard.explanation) fb.appendChild(el("p", { text: doneCard.explanation }));
    var correctOpt = optionById(doneCard, doneCard.answer);
    if (correctOpt && correctOpt.why) {
      fb.appendChild(el("p", { class: "zav-why-correct" }, [
        el("strong", { text: "Why " + correctOpt.id + " is right: " }), correctOpt.why
      ]));
    }
    if (Array.isArray(doneCard.key_points) && doneCard.key_points.length) {
      var ul = el("ul", { class: "zav-key-points" });
      doneCard.key_points.forEach(function (kp) { ul.appendChild(el("li", { text: kp })); });
      fb.appendChild(el("div", { class: "zav-subhead", text: "Key points" }));
      fb.appendChild(ul);
    }
    if (Array.isArray(doneCard.checks) && doneCard.checks.length) {
      fb.appendChild(el("div", { class: "zav-subhead", text: "Witness checks (not executed)" }));
      var checks = el("ul", { class: "zav-checks" });
      doneCard.checks.forEach(function (c) {
        checks.appendChild(el("li", {}, [
          el("code", { text: c.input }),
          el("span", { text: " -> " }),
          el("code", { text: c.expected })
        ]));
      });
      fb.appendChild(checks);
    }
    if (doneCard.repair_canonical && doneCard.verdict === "flawed") {
      fb.appendChild(el("div", { class: "zav-subhead", text: "Reference fix" }));
      fb.appendChild(el("pre", { class: "zav-fix", text: doneCard.repair_canonical }));
    }
    panel.appendChild(fb);
  }

  function renderDrillCard(panel) {
    var card = drill.cards[drill.idx];
    var item = drill.item;
    if (!card || !item) return;
    var done = !!(item.done && item.state);
    var doneCard = done ? (item.card || card) : null;
    var options = (doneCard && Array.isArray(doneCard.options)) ? doneCard.options : (card.options || []);
    var total = drill.cards.length;
    var pos = drill.idx + 1;
    var completed = drill.idx + (done ? 1 : 0);
    var busy = !!item.busy;
    var source = (card.source_context && card.source_context.language) ? card.source_context.language : "";
    var levelLabel = DRILL_LEVEL_LABELS[card.difficulty] || card.difficulty || "Standard";
    var qLabel = QUESTION_LABELS[card.question_type] || "Review check";

    var top = el("div", { class: "zav-drill-top", "data-fp": card.fp || "" }, [
      el("div", { class: "zav-drill-title-row" }, [
        el("span", { class: "zav-kicker", text: drill.reviewMode ? "Code Sense review" : "Code Sense" }),
        el("span", { class: "zav-drill-step", text: "Item " + pos + " of " + total })
      ]),
      el("div", { class: "zav-progress", role: "progressbar", "aria-label": "Code Sense progress", "aria-valuemin": "0", "aria-valuemax": String(total), "aria-valuenow": String(completed) }, [
        el("span", { class: "zav-progress-fill", style: "width:" + Math.round((completed / Math.max(1, total)) * 100) + "%" })
      ])
    ]);
    panel.appendChild(top);

    panel.appendChild(el("div", { class: "zav-badges" }, [
      el("span", { class: "zav-badge", text: source || "Code" }),
      el("span", { class: "zav-badge", text: levelLabel }),
      el("span", { class: "zav-badge", text: qLabel })
    ]));
    panel.appendChild(el("h3", { id: "zavQuestionTitle", class: "zav-drill-heading", tabindex: "-1", text: card.title || "Check this code" }));
    if (card.prompt) {
      panel.appendChild(el("p", { class: "zav-contract" }, [
        el("span", { class: "zav-contract-label", text: "Contract: " }), card.prompt
      ]));
    }
    panel.appendChild(renderDrillCode(card));

    var utility = el("div", { class: "zav-drill-utility" });
    if (card.hint && !done) {
      var hintBtn = el("button", {
        type: "button", class: "zav-link", text: item.hintShown ? "Hint shown" : "Hint",
        "aria-expanded": item.hintShown ? "true" : "false"
      });
      hintBtn.disabled = busy;
      hintBtn.addEventListener("click", function () {
        if (busy) return;
        item.hintShown = true;
        render();
        focusAfterRender("#zavHint");
      });
      utility.appendChild(hintBtn);
    }
    var reportBtn = el("button", {
      type: "button", class: "zav-link", text: item.reported ? "Reported" : (item.reportBusy ? "Reporting..." : "Report this item")
    });
    reportBtn.disabled = busy || item.reportBusy || item.reported;
    reportBtn.addEventListener("click", drillReport);
    utility.appendChild(reportBtn);
    panel.appendChild(utility);
    if (item.hintShown && card.hint) {
      panel.appendChild(el("p", { id: "zavHint", class: "zav-hint", role: "status", tabindex: "-1", text: "Hint: " + card.hint }));
    }
    if (item.reported) {
      panel.appendChild(el("p", { id: "zavReportNote", class: "zav-muted", role: "status", tabindex: "-1", text: "Reported. We will review this item and keep it out of your next session." }));
    }
    panel.appendChild(el("p", { id: "zavDrillError", class: "zav-alert", role: "alert", tabindex: "-1", hidden: item.error ? null : "hidden", text: item.error || "" }));

    panel.appendChild(el("p", { class: "zav-question", text: card.question || "Which review finding is correct?" }));

    if (!done) {
      var confRow = el("div", { class: "zav-confidence", role: "group", "aria-label": "Confidence before answering (optional)" });
      confRow.appendChild(el("span", { class: "zav-muted", text: "Confidence (optional):" }));
      [["sure", "Sure"], ["unsure", "Unsure"], ["guess", "Guessing"]].forEach(function (pair) {
        var chip = el("button", {
          type: "button", class: "zav-chip zav-conf-chip",
          "aria-pressed": item.confidence === pair[0] ? "true" : "false", text: pair[1]
        });
        chip.disabled = busy;
        chip.addEventListener("click", function () {
          if (busy) return;
          item.confidence = item.confidence === pair[0] ? "" : pair[0];
          render();
          focusAfterRender(item.selected ? ".zav-option-input:checked" : ".zav-option-input:not(:disabled)");
        });
        confRow.appendChild(chip);
      });
      panel.appendChild(confRow);
    }

    var answerId = doneCard ? doneCard.answer : "";
    var pickedId = item.state ? String(item.state.option_choice || "") : "";
    var tried = item.attempted || [];
    var list = el("div", { class: "zav-options", role: "radiogroup", "aria-labelledby": "zavQuestionTitle" });
    options.forEach(function (o) {
      var correct = done && o.correct === true;
      var wasTried = tried.indexOf(o.id) >= 0 && !correct;
      var isSelected = !done && item.selected === o.id;
      var mark = "";
      if (correct) mark = "Correct";
      else if (wasTried && done && o.id === pickedId) mark = "Your pick";
      else if (wasTried && done) mark = "Tried";
      else if (wasTried) mark = "Not this";
      var cls = "zav-option" + (isSelected ? " is-selected" : "") + (correct ? " is-correct" : "") + (wasTried ? " is-wrong" : "");
      var label = el("label", { class: cls });
      var input = el("input", {
        type: "radio", name: "zavOption", class: "zav-option-input", value: o.id
      });
      input.checked = isSelected;
      input.disabled = done || busy || wasTried;
      input.addEventListener("change", function () {
        if (!input.checked) return;
        item.selected = o.id;
        item.error = "";
        drillSyncSelection();
      });
      label.appendChild(input);
      label.appendChild(el("span", { class: "zav-option-letter", "aria-hidden": "true", text: o.id }));
      label.appendChild(el("span", { class: "zav-option-body" }, [
        el("span", { class: "zav-option-text" + (o.mono ? " zav-mono" : ""), text: o.text }),
        done && o.why ? el("span", { class: "zav-option-why" }, [
          el("strong", { text: (correct ? "Correct: " : "Why not: ") }),
          el("span", { text: o.why })
        ]) : null
      ]));
      if (mark) label.appendChild(el("span", { class: "zav-option-mark", text: mark }));
      list.appendChild(label);
    });
    panel.appendChild(list);

    renderDrillFeedback(panel, doneCard, item);

    var actions = el("div", { class: "zav-drill-actions" });
    if (!done) {
      var checkBtn = el("button", {
        type: "button", id: "zavCheckBtn", class: "zav-btn zav-btn-primary",
        text: busy ? "Checking..." : (item.hadWrong ? "Check again" : "Check answer")
      });
      checkBtn.disabled = busy || !item.selected;
      checkBtn.addEventListener("click", function () { drillAnswer("check"); });
      actions.appendChild(checkBtn);
      var revealBtn = el("button", {
        type: "button", class: "zav-btn", text: "Show answer"
      });
      revealBtn.disabled = busy;
      revealBtn.addEventListener("click", function () { drillAnswer("reveal"); });
      actions.appendChild(revealBtn);
    } else {
      var nextBtn = el("button", {
        type: "button", id: "zavNextBtn", class: "zav-btn zav-btn-primary",
        text: (drill.idx + 1 < drill.cards.length) ? "Next snippet" : "See results"
      });
      nextBtn.addEventListener("click", drillNext);
      actions.appendChild(nextBtn);
    }
    panel.appendChild(actions);
    if (item.error) {
      var errNode = overlay ? overlay.querySelector("#zavDrillError") : null;
      if (errNode) errNode.hidden = false;
    }
  }

  function renderDrillSummary(panel) {
    var results = drill.results.slice();
    var total = results.length;
    var firstTry = results.filter(function (r) { return r.first_attempt_correct; }).length;
    var sound = results.filter(function (r) { return r.verdict === "sound"; });
    var caught = sound.filter(function (r) { return r.first_attempt_correct; }).length;
    var falseAlarms = sound.filter(function (r) { return !!r.had_wrong; }).length;
    var missed = results.filter(function (r) { return !r.first_attempt_correct; });
    var weak = {};
    missed.forEach(function (r) {
      var fam = r.defect_family || "none";
      if (fam === "none" || fam === "review_only") return;
      weak[fam] = (weak[fam] || 0) + 1;
    });
    var weakKeys = Object.keys(weak).sort(function (a, b) { return weak[b] - weak[a] || a.localeCompare(b); });
    var confident = results.filter(function (r) { return !!r.confidence; });
    var confidentOk = confident.filter(function (r) { return r.first_attempt_correct; }).length;

    panel.appendChild(el("span", { class: "zav-kicker", text: drill.reviewMode ? "Review complete" : "Code Sense complete" }));
    panel.appendChild(el("h3", { id: "zavSummaryTitle", class: "zav-drill-heading", tabindex: "-1", text: total ? "You checked " + total + (total === 1 ? " snippet." : " snippets.") : "Nothing checked yet." }));

    var grid = el("div", { class: "zav-stats" });
    function stat(label, value, note, tone) {
      grid.appendChild(el("div", { class: "zav-stat" + (tone ? " " + tone : "") }, [
        el("span", { class: "zav-stat-label", text: label }),
        el("strong", { class: "zav-stat-value", text: value }),
        el("span", { class: "zav-stat-note", text: note })
      ]));
    }
    stat("First-try calls", firstTry + " of " + total, "Solved without a miss or reveal");
    stat("Sound code caught", caught + " of " + sound.length, sound.length ? "Called sound on the first try" : "No sound cards in this set", sound.length && caught === sound.length ? "is-good" : "");
    stat("False alarms", String(falseAlarms), falseAlarms ? "Called sound code buggy" : "No sound code flagged", falseAlarms === 0 ? "is-good" : "is-warn");
    stat("Needs another look", String(missed.length), missed.length ? "Review these next" : "Clean session", missed.length ? "is-warn" : "is-good");
    panel.appendChild(grid);

    var insight = el("div", { class: "zav-summary-notes" });
    if (weakKeys.length) {
      insight.appendChild(el("p", {}, [
        el("strong", { text: "Weakest area: " }),
        el("span", { text: FAMILY_LABELS[weakKeys[0]] || weakKeys[0] })
      ]));
    } else if (missed.length && falseAlarms > 0) {
      insight.appendChild(el("p", {}, [
        el("strong", { text: "Watch: " }),
        el("span", { text: "sound code false alarms" })
      ]));
    } else if (total) {
      insight.appendChild(el("p", {}, [el("strong", { text: "No weak area this session. " }), el("span", { text: "Try a harder level or another language." })]));
    }
    if (confident.length >= 3) {
      insight.appendChild(el("p", { class: "zav-muted" }, [
        el("strong", { text: "Confidence check: " }),
        el("span", { text: firstTry + " of " + total + " first-try overall; " + confidentOk + " of " + confident.length + " when you marked confidence." })
      ]));
    }
    if (drill.progress && drill.progress.counts && drill.progress.counts.checked) {
      var c = drill.progress.counts;
      insight.appendChild(el("p", { class: "zav-muted", text: "All-time: " + c.checked + " checked, " + c.first_try + " first-try catches, " + c.false_alarms + " false alarms." }));
    }
    panel.appendChild(insight);

    if (missed.length) {
      panel.appendChild(el("div", { class: "zav-subhead", text: "Review these" }));
      var missedList = el("div", { class: "zav-missed-list" });
      missed.forEach(function (r) {
        var card = r.card || (drill.cards[r.idx] || {});
        var chosen = r.chosen ? optionById(card, r.chosen) : null;
        var correct = r.answer ? optionById(card, r.answer) : null;
        var block = el("div", { class: "zav-missed-item" });
        block.appendChild(el("div", { class: "zav-missed-head" }, [
          el("strong", { text: r.title || card.title || "Code check" }),
          el("span", { class: "zav-badge", text: r.revealed ? "Revealed" : (r.status === "solved" ? "Solved on retry" : "Missed") })
        ]));
        block.appendChild(el("p", { class: "zav-muted" }, [
          el("span", { text: "Your pick: " }),
          el("span", { text: chosen ? (chosen.id + ". " + chosen.text) : "none (answer revealed)" })
        ]));
        if (correct) block.appendChild(el("p", {}, [
          el("strong", { text: "Correct: " }),
          el("span", { text: correct.id + ". " + correct.text })
        ]));
        if (r.explanation) block.appendChild(el("p", { class: "zav-muted", text: r.explanation }));
        missedList.appendChild(block);
      });
      panel.appendChild(missedList);
    }

    var actions = el("div", { class: "zav-drill-actions" });
    var moreBtn = el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "5 more snippets" });
    moreBtn.addEventListener("click", loadDrill);
    actions.appendChild(moreBtn);
    if (missed.length) {
      var reviewBtn = el("button", {
        type: "button", class: "zav-btn",
        text: "Review misses (" + missed.length + ")"
      });
      reviewBtn.addEventListener("click", startReviewMisses);
      actions.appendChild(reviewBtn);
    }
    var doneBtn = el("button", { type: "button", class: "zav-btn", text: "Done" });
    doneBtn.addEventListener("click", close);
    actions.appendChild(doneBtn);
    panel.appendChild(actions);
  }

  function renderCodeDrill(panel) {
    renderDrillDomainBar(panel);
    panel.appendChild(renderDrillToolbar());
    if (drill.loading) {
      panel.appendChild(el("div", { class: "zav-drill-loading", role: "status", "aria-live": "polite" }, [
        el("strong", { text: "Preparing Code Sense..." }),
        el("p", { class: "zav-muted", text: "Picking a balanced set: sound and buggy snippets in Python, JavaScript and SQL." })
      ]));
      return;
    }
    if (drill.error && !drill.cards.length) {
      var box = el("div", { class: "zav-feedback is-wrong", role: "alert" }, [
        el("strong", { text: "Could not load Code Sense" }),
        el("p", { text: drill.error })
      ]);
      var retry = el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Try again" });
      retry.addEventListener("click", loadDrill);
      box.appendChild(retry);
      panel.appendChild(box);
      return;
    }
    if (drill.summary) { renderDrillSummary(panel); return; }
    if (!drill.cards.length) {
      panel.appendChild(el("p", { class: "zav-muted", text: "No Code Sense cards loaded." }));
      return;
    }
    renderDrillCard(panel);
  }

  function renderVerifyTab(panel) {
    var domBar = el("div", { class: "zav-domains" });
    (state.domains || []).forEach(function (d) {
      domBar.appendChild(el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.domain === d.domain ? "true" : "false",
        text: d.label,
        onclick: function () { loadSchemaAndDeck(d.domain); }
      }));
    });
    panel.appendChild(domBar);

    var card = state.cards[state.cardIdx];
    if (!card) {
      panel.appendChild(el("p", { class: "zav-muted", text: "No verification cards loaded for this domain." }));
      return;
    }

    panel.appendChild(el("h3", { text: card.title || "Verification check" }));
    panel.appendChild(el("p", { text: card.prompt || "" }));
    var ctxEl = renderContext(card);
    if (ctxEl) panel.appendChild(ctxEl);

    if (state.result) {
      var st = state.result.state || {};
      var oracle = state.result.oracle || {};
      var fb = el("div", { class: "zav-feedback" }, [
        el("strong", { text: st.status === "solved" ? "Verified correct. " : ("Not quite (" + friendlyReason(st.reason) + "). ") }),
        state.result.card && state.result.card.explanation ? el("p", { text: state.result.card.explanation }) : null
      ]);
      if (state.result.signed_proof) {
        var proofLine = el("p", { class: "zav-muted" }, [
          "Saved as a verifiable proof. "
        ]);
        proofLine.appendChild(el("button", {
          type: "button",
          class: "zav-link",
          text: "View proofs",
          onclick: function () { open("proofs"); }
        }));
        fb.appendChild(proofLine);
      }
      panel.appendChild(fb);
      panel.appendChild(el("div", { class: "zav-row" }, [
        el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Next card", onclick: function () { nextCard(); } })
      ]));
      return;
    }

    panel.appendChild(el("div", { class: "zav-row" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.verdict === "sound" ? "true" : "false",
        text: "Looks right",
        onclick: function () { state.verdict = "sound"; state.marked = []; render(); }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.verdict === "flawed" ? "true" : "false",
        text: "Has a flaw",
        onclick: function () { state.verdict = "flawed"; render(); }
      })
    ]));

    if (state.verdict === "flawed") {
      panel.appendChild(el("p", { class: "zav-muted", text: "Tap the flawed part(s)." }));
      (card.units || []).forEach(function (u) {
        var uid = Number(u.id);
        var selected = state.marked.indexOf(uid) >= 0;
        panel.appendChild(el("button", {
          type: "button",
          class: "zav-unit",
          "aria-pressed": selected ? "true" : "false",
          onclick: function () {
            var idx = state.marked.indexOf(uid);
            if (idx >= 0) state.marked.splice(idx, 1);
            else state.marked.push(uid);
            render();
          }
        }, [
          el("span", { class: "zav-unit-num", text: String(uid) + "." }),
          el("span", { text: String(u.text || "") })
        ]));
      });
    }

    panel.appendChild(el("p", { class: "zav-muted", text: "Confidence (optional)" }));
    panel.appendChild(el("div", { class: "zav-row" }, ["sure", "unsure", "guess"].map(function (c) {
      return el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.confidence === c ? "true" : "false",
        text: c.charAt(0).toUpperCase() + c.slice(1),
        onclick: function () { state.confidence = state.confidence === c ? "" : c; render(); }
      });
    })));

    var ta = el("textarea", {
      class: "zav-textarea",
      placeholder: "Explain why in your own words (required for credit)...",
      "aria-label": "Causal explanation"
    });
    ta.value = state.explanation;
    ta.addEventListener("input", function () { state.explanation = ta.value; });
    panel.appendChild(ta);

    panel.appendChild(el("div", { class: "zav-row" }, [
      el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Check answer", disabled: state.verdict ? null : "disabled", onclick: submitCheck }),
      el("button", { type: "button", class: "zav-btn", text: "Next card", onclick: function () { nextCard(); } })
    ]));
  }

  function nextCard() {
    state.cardIdx = state.cards.length ? ((state.cardIdx + 1) % state.cards.length) : 0;
    state.verdict = "";
    state.marked = [];
    state.explanation = "";
    state.confidence = "";
    state.result = null;
    render();
  }

  function friendlyReason(reason) {
    var r = String(reason || "").toLowerCase();
    if (!r) return "needs another look";
    var map = {
      wrong_verdict: "check the verdict again",
      missed_flaw: "a flaw was missed",
      false_positive: "that part is actually sound",
      incomplete_marks: "mark every flawed part",
      wrong_marks: "recheck the marked parts",
      wrong_answer: "recheck your explanation",
      low_effort: "add a little more reasoning"
    };
    return map[r] || "needs another look";
  }

  function renderProofsTab(panel) {
    if (state.chain) {
      panel.appendChild(el("p", {
        class: "zav-muted",
        text: state.chain.ok
          ? ("Your saved attempts are verified intact (" + (state.chain.checked || 0) + " checks).")
          : ("Your saved attempts need attention (" + (state.chain.checked || 0) + " checks). You can keep practicing normally.")
      }));
    }
    if (!state.proofs.length) {
      panel.appendChild(el("p", { class: "zav-muted", text: "No verified proofs yet. Solve a verification check, teach-back, viva, or oral recall to earn one." }));
      return;
    }
    state.proofs.forEach(function (p) {
      var fresh = p.freshness || {};
      var fStatus = fresh.status || "unknown";
      var sel = el("select", { class: "zav-btn", "aria-label": "Disclosure level" }, [
        el("option", { value: "badge", text: "Badge only" }),
        el("option", { value: "summary", text: "Summary", selected: "selected" }),
        el("option", { value: "transcript", text: "With excerpt" })
      ]);
      var linkOut = el("p", { class: "zav-muted zav-code", text: "" });
      panel.appendChild(el("div", { class: "zav-proof-card" }, [
        el("div", { class: "zav-row" }, [
          el("strong", { text: p.title || p.topic }),
          el("span", { class: "zav-badge zav-badge-" + fStatus, text: fStatus.replace("_", " ") }),
          el("span", { class: "zav-badge", text: "Verified" })
        ]),
        el("p", {
          class: "zav-muted",
          text: "Topic: " + (p.topic || "General") +
            (fresh.retrievability !== null && fresh.retrievability !== undefined ? (" | Recall: " + Math.round(fresh.retrievability * 100) + "%") : "")
        }),
        el("div", { class: "zav-row" }, [
          sel,
          el("button", {
            type: "button",
            class: "zav-btn",
            text: "Create verification link",
            onclick: function () { shareProof(p.id, sel.value, linkOut); }
          })
        ]),
        linkOut
      ]));
    });
  }

  function runAudit() {
    state.error = "";
    state.auditResult = null;
    api("/api/learning/verify_audit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        domain: state.domain,
        text: state.auditText,
        source_text: state.auditSource
      })
    }).then(function (res) {
      state.auditResult = res;
      render();
    }).catch(function (err) {
      state.error = String(err.message || err);
      render();
    });
  }

  function renderAuditTab(panel) {
    var domBar = el("div", { class: "zav-domains" });
    var list = state.domains.length ? state.domains : [
      { domain: "math_derivation", label: "Math derivation check" },
      { domain: "claim_citation", label: "Claim & citation check" },
      { domain: "chart_data", label: "Chart & data check" },
      { domain: "contract_policy", label: "Contract & policy check" },
      { domain: "agent_output", label: "Agent plan & trace check" },
      { domain: "code", label: "Code review" }
    ];
    list.forEach(function (d) {
      domBar.appendChild(el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.domain === d.domain ? "true" : "false",
        text: d.label,
        onclick: function () { state.domain = d.domain; state.auditResult = null; render(); }
      }));
    });
    panel.appendChild(domBar);
    panel.appendChild(el("p", {
      class: "zav-muted",
      text: "Paste any AI output to check it against clear rules in seconds. Nothing is sent to an external model."
    }));
    var srcTa = el("textarea", {
      class: "zav-textarea",
      placeholder: "Optional source passage, CSV/JSON series, or tool allowlist JSON...",
      "aria-label": "Audit reference source"
    });
    srcTa.value = state.auditSource;
    srcTa.addEventListener("input", function () { state.auditSource = srcTa.value; });
    panel.appendChild(srcTa);
    var txtTa = el("textarea", {
      class: "zav-textarea",
      placeholder: "Paste the AI output (math steps, claims, policy clauses, JSON agent trace, or code)...",
      "aria-label": "AI output to audit"
    });
    txtTa.value = state.auditText;
    txtTa.addEventListener("input", function () { state.auditText = txtTa.value; });
    panel.appendChild(txtTa);
    panel.appendChild(el("div", { class: "zav-row" }, [
      el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Check output", onclick: runAudit })
    ]));
    if (state.auditResult) {
      var o = state.auditResult.oracle || {};
      var flagged = (state.auditResult.card && state.auditResult.card.target_units) || [];
      panel.appendChild(el("div", { class: "zav-feedback" }, [
        el("strong", { text: o.ok === true ? "Check passed. " : (o.ok === false ? "Issue detected. " : "Inconclusive. ") }),
        o.reason ? el("p", { class: "zav-muted", text: o.reason }) : null,
        flagged.length ? el("p", { class: "zav-code", text: "Parts to check: " + flagged.join(", ") }) : null
      ]));
    }
  }

  function renderCheckPanel(panel) {
    var drillHere = state.domain === "code";
    panel.appendChild(el("div", { class: "zav-tabs zav-modes", role: "group", "aria-label": "Check input mode" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.mode === "sample" ? "true" : "false",
        text: drillHere ? "Code Sense" : "Sample card",
        onclick: function () {
          state.mode = "sample";
          if (drillHere) {
            if (!drill.active) loadDrill();
            else render();
            return;
          }
          if (!state.cards.length) loadSchemaAndDeck(state.domain);
          else render();
        }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.mode === "paste" ? "true" : "false",
        text: "Paste text",
        onclick: function () { state.mode = "paste"; render(); }
      })
    ]));
    if (state.mode === "paste") renderAuditTab(panel);
    else if (state.domain === "code") renderCodeDrill(panel);
    else renderVerifyTab(panel);
  }

  function render() {
    var root = ensureOverlay();
    root.innerHTML = "";
    var panel = el("div", { class: "zav-panel", tabindex: "-1" });
    panel.appendChild(el("div", { class: "zav-head" }, [
      el("h2", { class: "zav-title", text: isEmbedded() ? "Zivo Code Sense" : "Check the AI" }),
      el("button", { type: "button", class: "zav-btn", id: "zavCloseBtn", text: "Close", onclick: close })
    ]));
    panel.appendChild(el("div", { class: "zav-tabs" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "check" ? "true" : "false",
        text: "Check",
        onclick: function () {
          state.tab = "check";
          if (state.domain === "code") {
            if (!drill.active) loadDrill();
            else render();
          } else if (state.mode === "sample" && !state.cards.length) loadSchemaAndDeck(state.domain);
          else render();
        }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "proofs" ? "true" : "false",
        text: "Proofs",
        onclick: function () { state.tab = "proofs"; loadProofs(); }
      })
    ]));
    if (state.error) {
      panel.appendChild(el("p", { class: "zav-muted", text: state.error }));
    }
    if (state.tab === "proofs") renderProofsTab(panel);
    else renderCheckPanel(panel);
    root.appendChild(panel);
  }

  function open(tab) {
    var want = tab || "verify";
    if (!isOpen()) lastFocus = document.activeElement || null;
    if (want === "proofs") {
      state.tab = "proofs";
    } else if (want === "audit") {
      state.tab = "check";
      state.mode = "paste";
    } else {
      state.tab = "check";
      state.mode = "sample";
      state.domain = "code";
    }
    var root = ensureOverlay();
    root.removeAttribute("hidden");
    if (state.tab === "proofs") {
      render();
      loadProofs();
      if (!isEmbedded()) focusAfterRender("#zavCloseBtn");
    } else if (state.mode === "paste") {
      render();
      if (!isEmbedded()) focusAfterRender("#zavCloseBtn");
    } else {
      loadDrill();
    }
  }

  function close() {
    if (isEmbedded()) return;
    if (overlay) overlay.setAttribute("hidden", "hidden");
    drill.seq += 1;
    var back = lastFocus;
    lastFocus = null;
    if (back && back.isConnected && back.focus) {
      try { back.focus({ preventScroll: true }); } catch (e) {}
    }
  }

  function isOpen() {
    return !!(overlay && !overlay.hasAttribute("hidden"));
  }

  function trapOverlayFocus(ev) {
    if (!overlay) return;
    var nodes = Array.prototype.slice.call(overlay.querySelectorAll(
      'button:not([disabled]), select:not([disabled]), input:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
    )).filter(function (n) {
      return n.offsetParent !== null || n === document.activeElement;
    });
    if (!nodes.length) { ev.preventDefault(); return; }
    var first = nodes[0];
    var last = nodes[nodes.length - 1];
    var active = document.activeElement;
    if (ev.shiftKey && (active === first || !overlay.contains(active))) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && (active === last || !overlay.contains(active))) {
      ev.preventDefault();
      first.focus();
    }
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && isOpen()) { close(); return; }
    if (ev.key === "Tab" && isOpen()) { trapOverlayFocus(ev); return; }
    if (ev.altKey && (ev.key === "v" || ev.key === "V")) {
      ev.preventDefault();
      if (isOpen()) close();
      else open("verify");
    }
  });

  function openReviewLoop() {
    close();
    try {
      if (typeof window.openReviewOverlay === "function") window.openReviewOverlay("review");
      else if (typeof window.navigatePage === "function") window.navigatePage("review");
    } catch (e) {}
  }

  function openLearnLoop() {
    close();
    try { if (typeof window.navigatePage === "function") window.navigatePage("tutor"); } catch (e) {}
  }

  function openDefendLoop() {
    close();
    try {
      if (window.ZivoVoicePipeline && typeof window.ZivoVoicePipeline.openSpokenReview === "function") {
        window.ZivoVoicePipeline.openSpokenReview({ autoStart: true });
        return;
      }
    } catch (e) {}
    openReviewLoop();
  }

  function mountDailyLoopNav() {
    // The simple study shell owns the sidebar; never move Review into the retired daily loop.
    if (document.body && document.body.getAttribute("data-zs-simple") === "1") return;
    var nav = document.getElementById("sideNav");
    if (!nav || document.getElementById("zavDailyLoop")) return;
    var icons = {
      learn: '<path d="M4.5 7.2A3.2 3.2 0 0 1 7.7 4h8.6a3.2 3.2 0 0 1 3.2 3.2v5.6a3.2 3.2 0 0 1-3.2 3.2h-3.9l-4.2 3.1V16H7.7a3.2 3.2 0 0 1-3.2-3.2V7.2Z"/><path d="M8.6 8.1h6.8M8.6 11h4.4"/>',
      check: '<path d="M12 3.6 5.5 6v5.4c0 4 2.7 7.4 6.5 9 3.8-1.6 6.5-5 6.5-9V6L12 3.6Z"/><path d="m9 12 2.1 2.1 4-4.3"/>',
      defend: '<path d="M4 12v3M8 8v11M12 5v14M16 9v9M20 11v5"/>'
    };
    function loopBtn(loop, label, title, aria, onclick) {
      var icon = el("span", { class: "zav-loop-ico", "aria-hidden": "true" });
      icon.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">' + icons[loop] + '</svg>';
      return el("button", {
        type: "button",
        class: "zav-loop-btn",
        "data-loop": loop,
        "aria-label": aria,
        title: title,
        onclick: onclick
      }, [icon, el("span", { class: "zav-loop-label", text: label })]);
    }
    var wrap = el("div", { class: "zav-daily-loop", id: "zavDailyLoop", role: "group", "aria-label": "Daily learning loop" }, [
      el("div", { class: "zav-daily-loop-label", text: "Daily loop" }),
      loopBtn("learn", "Learn", "Learn (Alt+L)", "Learn: open Tutor", openLearnLoop),
      loopBtn("check", "Check the AI", "Check the AI (Alt+V)", "Check the AI", function () { open("verify"); }),
      loopBtn("defend", "Defend out loud", "Defend out loud: spoken review and viva", "Defend out loud", openDefendLoop)
    ]);
    // Reuse the existing Review button so the due badge, aria state and focus
    // return handlers stay wired to a single Review entry point.
    var reviewBtn = document.getElementById("reviewOpenBtn");
    if (reviewBtn) {
      reviewBtn.classList.add("zav-loop-btn", "zav-loop-review");
      reviewBtn.setAttribute("data-loop", "review");
      wrap.appendChild(reviewBtn);
    } else {
      wrap.appendChild(loopBtn("review", "Review before you forget", "Review before you forget", "Review before you forget", openReviewLoop));
    }
    nav.insertBefore(wrap, nav.firstChild);
  }

  function mountLoops() {
    drillLoadPrefs();
    mountDailyLoopNav();
    if (isEmbedded()) {
      var root = ensureOverlay();
      root.removeAttribute("hidden");
      open("verify");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountLoops);
  } else {
    mountLoops();
  }

  window.ZivoAgiVerify = { open: open, close: close, isOpen: isOpen, mountDailyLoopNav: mountDailyLoopNav };
})();
