/* Zivo AGI-ready multi-domain Check-the-AI & Signed Proofs panel.
   Exposes window.ZivoAgiVerify = { open(tab?), close(), isOpen() }.
   Shortcut: Alt+V opens the panel. No em/en dashes. */
(function () {
  "use strict";

  var state = {
    tab: "check",
    mode: "sample",
    domain: "claim_citation",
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
      "aria-label": "Check the AI",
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
    state.confidence = "";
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
        el("strong", { text: st.status === "solved" ? "Verified correct. " : ("Not quite (" + (st.reason || "wrong") + "). ") }),
        el("span", { class: "zav-badge", text: "oracle: " + (oracle.method || "static") }),
        oracle.reason ? el("p", { class: "zav-muted", text: oracle.reason }) : null,
        state.result.card && state.result.card.explanation ? el("p", { text: state.result.card.explanation }) : null
      ]);
      if (state.result.signed_proof) {
        var proofLine = el("p", { class: "zav-muted" }, [
          "Signed proof minted (" + state.result.signed_proof.signing_kid + "). "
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

  function renderCheckPanel(panel) {
    panel.appendChild(el("div", { class: "zav-tabs zav-modes", role: "group", "aria-label": "Check input mode" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.mode === "sample" ? "true" : "false",
        text: "Sample card",
        onclick: function () {
          state.mode = "sample";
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
    else renderVerifyTab(panel);
  }

  function render() {
    var root = ensureOverlay();
    root.innerHTML = "";
    var panel = el("div", { class: "zav-panel" });
    panel.appendChild(el("div", { class: "zav-head" }, [
      el("h2", { class: "zav-title", text: "Check the AI" }),
      el("button", { type: "button", class: "zav-btn", text: "Close", onclick: close })
    ]));
    panel.appendChild(el("div", { class: "zav-tabs" }, [
      el("button", {
        type: "button",
        class: "zav-chip",
        "aria-pressed": state.tab === "check" ? "true" : "false",
        text: "Check",
        onclick: function () {
          state.tab = "check";
          if (state.mode === "sample" && !state.cards.length) loadSchemaAndDeck(state.domain);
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
    if (want === "proofs") {
      state.tab = "proofs";
    } else if (want === "audit") {
      state.tab = "check";
      state.mode = "paste";
    } else {
      state.tab = "check";
      state.mode = "sample";
    }
    var root = ensureOverlay();
    root.removeAttribute("hidden");
    if (state.tab === "proofs") loadProofs();
    else if (state.mode === "paste") render();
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
    mountDailyLoopNav();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountLoops);
  } else {
    mountLoops();
  }

  window.ZivoAgiVerify = { open: open, close: close, isOpen: isOpen, mountDailyLoopNav: mountDailyLoopNav };
})();
