/* Zivo AGI-ready multi-domain Check-the-AI & Signed Proofs panel.
   Exposes window.ZivoAgiVerify = { open(tab?), close(), isOpen() }.
   Shortcut: Alt+V opens the panel. No em/en dashes. */
(function () {
  "use strict";

  var state = {
    tab: "verify",
    domain: "claim_citation",
    domains: [],
    cards: [],
    cardIdx: 0,
    verdict: "",
    confidence: "unsure",
    marked: [],
    explanation: "",
    result: null,
    proofs: [],
    chain: null,
    auditText: "",
    auditSource: "",
    auditResult: null,
    daily: null,
    error: ""
  };

  var overlay = null;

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
      "aria-label": "Check the AI and Signed Proofs",
      hidden: "hidden"
    });
    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay) close();
    });
    document.body.appendChild(overlay);
    return overlay;
  }

  function loadSchemaAndDeck(domain) {
    state.error = "";
    state.result = null;
    state.verdict = "";
    state.marked = [];
    state.explanation = "";
    var p = state.domains.length
      ? Promise.resolve()
      : api("/api/learning/verify_schema").then(function (d) {
          state.domains = (d.schema && d.schema.domains) || [];
        });
    return p.then(function () {
      state.domain = domain || state.domain || "claim_citation";
      return api("/api/learning/verify_deck?domain=" + encodeURIComponent(state.domain));
    }).then(function (d) {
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
    api("/api/learning/verify_check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        domain: state.domain,
        fp: card.fp || "",
        card_index: state.cardIdx,
        action: "check",
        verdict_choice: state.verdict,
        marked_units: state.marked.slice(),
        explanation: state.explanation,
        confidence: state.confidence
      })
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

    panel.appendChild(el("div", { class: "zav-row" }, ["sure", "unsure", "guess"].map(function (c) {
      return el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.confidence === c ? "true" : "false",
        text: c.charAt(0).toUpperCase() + c.slice(1),
        onclick: function () { state.confidence = c; render(); }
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
      el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Check verdict", onclick: submitCheck }),
      el("button", {
        type: "button",
        class: "zav-btn",
        text: "Next card",
        onclick: function () {
          state.cardIdx = (state.cardIdx + 1) % state.cards.length;
          state.verdict = "";
          state.marked = [];
          state.explanation = "";
          state.result = null;
          render();
        }
      })
    ]));

    if (state.result) {
      var st = state.result.state || {};
      var oracle = state.result.oracle || {};
      var fb = el("div", { class: "zav-feedback" }, [
        el("strong", { text: st.status === "solved" ? "Verified correct. " : ("Not quite (" + (st.reason || "wrong") + "). ") }),
        el("span", { class: "zav-badge", text: "oracle: " + (oracle.method || "static") }),
        oracle.reason ? el("p", { class: "zav-muted", text: oracle.reason }) : null,
        state.result.card && state.result.card.explanation ? el("p", { text: state.result.card.explanation }) : null,
        state.result.signed_proof ? el("p", {
          class: "zav-muted",
          text: "Signed proof minted (" + state.result.signed_proof.signing_kid + "). View it in Signed Proofs."
        }) : null
      ]);
      panel.appendChild(fb);
    }
  }

  function renderProofsTab(panel) {
    if (state.chain) {
      panel.appendChild(el("p", {
        class: "zav-muted",
        text: "Attempt hash chain: " + (state.chain.ok ? "INTACT" : "BROKEN") + " (" + (state.chain.checked || 0) + " chained attempts)"
      }));
    }
    if (!state.proofs.length) {
      panel.appendChild(el("p", { class: "zav-muted", text: "No signed proofs yet. Solve a verification check, teach-back, viva, or oral recall to earn one." }));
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
          el("span", { class: "zav-badge", text: p.grader_type || "verified" })
        ]),
        el("p", {
          class: "zav-muted",
          text: "Topic: " + (p.topic || "General") + " | Key: " + (p.signing_kid || "none") +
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

  function loadDaily() {
    state.error = "";
    return Promise.all([
      api("/api/review/insights").catch(function () { return null; }),
      api("/api/proofs").catch(function () { return { proofs: [] }; })
    ]).then(function (res) {
      state.daily = { insights: res[0], proofs: res[1].proofs || [] };
      render();
    }).catch(function (err) {
      state.error = String(err.message || err);
      render();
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
      text: "Paste any AI output to audit deterministically with zero LLM cost (SymPy, AST, SQLite, citation match, numeric recompute, clause lint, or DAG validator)."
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
      el("button", { type: "button", class: "zav-btn zav-btn-primary", text: "Run deterministic audit", onclick: runAudit })
    ]));
    if (state.auditResult) {
      var o = state.auditResult.oracle || {};
      var flagged = (state.auditResult.card && state.auditResult.card.target_units) || [];
      panel.appendChild(el("div", { class: "zav-feedback" }, [
        el("strong", { text: o.ok === true ? "Oracle passed. " : (o.ok === false ? "Issue detected. " : "Inconclusive. ") }),
        el("span", { class: "zav-badge", text: "oracle: " + (o.method || "static") }),
        o.reason ? el("p", { class: "zav-muted", text: o.reason }) : null,
        flagged.length ? el("p", { class: "zav-code", text: "Flagged units: " + flagged.join(", ") }) : null
      ]));
    }
  }

  function renderDailyTab(panel) {
    var d = state.daily || {};
    var ins = d.insights || {};
    var due = (ins.due && ins.due.due_now) || 0;
    var cal = ins.calibration || {};
    var proofs = d.proofs || [];
    var freshCount = proofs.filter(function (p) { return p.freshness && p.freshness.status === "fresh"; }).length;
    var staleCount = proofs.filter(function (p) { return p.freshness && p.freshness.status === "stale"; }).length;
    panel.appendChild(el("p", {
      class: "zav-muted",
      text: "The one loop frontier chatbots cannot replace: Learn -> Check the AI -> Defend out loud -> Review before you forget."
    }));
    var focusOn = document.body.classList.contains("zivo-focus-loop");
    panel.appendChild(el("div", { class: "zav-row" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": focusOn ? "true" : "false",
        text: focusOn ? "Daily loop focus: ON (click to show saved, review and files shortcuts)" : "Enable Daily loop focus (hide saved, review and files shortcuts)",
        onclick: function () { setFocusMode(!document.body.classList.contains("zivo-focus-loop")); render(); }
      })
    ]));
    var steps = [
      { n: "1", title: "Learn", body: "Ask a question in chat with predict-first checks, hints and a clear visual when it helps.", action: "Open Learn", go: openLearnLoop },
      { n: "2", title: "Check the AI", body: "Audit code, claims, math, charts, contracts, and agent traces with deterministic checks.", action: "Open Check the AI", go: function () { state.tab = "verify"; loadSchemaAndDeck(state.domain); } },
      { n: "3", title: "Defend out loud", body: "Say it back in your own words and answer a live viva, with signed server-graded proof when you pass.", action: "Defend out loud", go: openDefendLoop },
      { n: "4", title: "Review before you forget", body: "Due now: " + due + " | Proofs fresh: " + freshCount + " / stale: " + staleCount +
        (cal.brier_score !== null && cal.brier_score !== undefined ? (" | Brier: " + cal.brier_score) : ""),
        action: "Review", go: openReviewLoop }
    ];
    steps.forEach(function (s) {
      panel.appendChild(el("div", { class: "zav-proof-card" }, [
        el("div", { class: "zav-row" }, [
          el("strong", { text: s.n + ". " + s.title }),
          el("button", { type: "button", class: "zav-btn", text: s.action, onclick: s.go })
        ]),
        el("p", { class: "zav-muted", text: s.body })
      ]));
    });
  }

  function render() {
    var root = ensureOverlay();
    root.innerHTML = "";
    var panel = el("div", { class: "zav-panel" });
    panel.appendChild(el("div", { class: "zav-head" }, [
      el("h2", { class: "zav-title", text: "Check the AI & Signed Proofs" }),
      el("button", { type: "button", class: "zav-btn", text: "Close", onclick: close })
    ]));
    panel.appendChild(el("div", { class: "zav-tabs" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "verify" ? "true" : "false",
        text: "Check the AI (6 domains)",
        onclick: function () { state.tab = "verify"; loadSchemaAndDeck(state.domain); }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "audit" ? "true" : "false",
        text: "Audit AI output",
        onclick: function () { state.tab = "audit"; render(); }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "daily" ? "true" : "false",
        text: "Daily loop",
        onclick: function () { state.tab = "daily"; loadDaily(); }
      }),
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "proofs" ? "true" : "false",
        text: "Signed Proofs",
        onclick: function () { state.tab = "proofs"; loadProofs(); }
      })
    ]));
    if (state.error) {
      panel.appendChild(el("p", { class: "zav-muted", text: state.error }));
    }
    if (state.tab === "verify") renderVerifyTab(panel);
    else if (state.tab === "audit") renderAuditTab(panel);
    else if (state.tab === "daily") renderDailyTab(panel);
    else renderProofsTab(panel);
    root.appendChild(panel);
  }

  function open(tab) {
    state.tab = (tab === "proofs" || tab === "audit" || tab === "daily") ? tab : "verify";
    var root = ensureOverlay();
    root.removeAttribute("hidden");
    if (state.tab === "proofs") loadProofs();
    else if (state.tab === "daily") loadDaily();
    else if (state.tab === "audit") render();
    else loadSchemaAndDeck(state.domain);
  }

  function close() {
    if (overlay) overlay.setAttribute("hidden", "hidden");
  }

  function isOpen() {
    return !!(overlay && !overlay.hasAttribute("hidden"));
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && isOpen()) close();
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
        window.ZivoVoicePipeline.openSpokenReview();
        return;
      }
    } catch (e) {}
    openReviewLoop();
  }

  function mountDailyLoopNav() {
    var nav = document.getElementById("sideNav");
    if (!nav || document.getElementById("zavDailyLoop")) return;
    var wrap = el("div", { class: "zav-daily-loop", id: "zavDailyLoop", role: "group", "aria-label": "Daily learning loop" }, [
      el("div", { class: "zav-daily-loop-label", text: "Daily loop" }),
      el("button", {
        type: "button", class: "zav-loop-btn", "data-loop": "learn",
        "aria-label": "Learn: open Tutor", title: "Learn (Alt+L)",
        text: "Learn", onclick: openLearnLoop
      }),
      el("button", {
        type: "button", class: "zav-loop-btn", "data-loop": "check",
        "aria-label": "Check the AI", title: "Check the AI (Alt+V)",
        text: "Check the AI", onclick: function () { open("verify"); }
      }),
      el("button", {
        type: "button", class: "zav-loop-btn", "data-loop": "defend",
        "aria-label": "Defend out loud", title: "Defend out loud: spoken review and viva",
        text: "Defend out loud", onclick: openDefendLoop
      }),
      el("button", {
        type: "button", class: "zav-loop-btn", "data-loop": "review",
        "aria-label": "Review before you forget", title: "Review before you forget",
        text: "Review before you forget", onclick: openReviewLoop
      })
    ]);
    nav.insertBefore(wrap, nav.firstChild);
  }

  function mountReviewLaunchers() {
    var reviewBtn = document.querySelector("#reviewOpenBtn");
    var host = reviewBtn ? reviewBtn.parentElement : null;
    if (!host || document.querySelector("#zavLaunchVerify")) return;
    var row = el("div", { class: "zav-side-row" }, [
      el("button", {
        id: "zavLaunchVerify",
        type: "button",
        class: "zav-side-btn",
        "aria-label": "Open Check the AI verification studio",
        title: "Check the AI (Alt+V)",
        text: "Check the AI",
        onclick: function () { open("verify"); }
      }),
      el("button", {
        id: "zavLaunchProofs",
        type: "button",
        class: "zav-side-btn",
        "aria-label": "Open Signed proofs",
        title: "Signed proofs",
        text: "Proofs",
        onclick: function () { open("proofs"); }
      })
    ]);
    if (host.parentElement) {
      host.parentElement.insertBefore(row, host.nextSibling);
    } else {
      host.appendChild(row);
    }
  }

  function mountLoops() {
    mountDailyLoopNav();
    mountReviewLaunchers();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountLoops);
  } else {
    mountLoops();
  }

  function setFocusMode(enabled) {
    var on = !!enabled;
    document.body.classList.toggle("zivo-focus-loop", on);
    try { localStorage.setItem("zivo-focus-loop", on ? "1" : "0"); } catch (e) {}
    return on;
  }

  try {
    var loopPref = localStorage.getItem("zivo-focus-loop");
    if ((loopPref === null || loopPref === "1") && document.body) {
      document.body.classList.add("zivo-focus-loop");
    }
  } catch (e) {
    if (document.body) document.body.classList.add("zivo-focus-loop");
  }

  window.ZivoAgiVerify = { open: open, close: close, isOpen: isOpen, mountReviewLaunchers: mountReviewLaunchers, mountDailyLoopNav: mountDailyLoopNav, setFocusMode: setFocusMode };
})();
