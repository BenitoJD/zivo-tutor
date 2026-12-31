/* Zivo safety UI (Workstream H Wave 1).
   Adds the Account "Security" card with sign out everywhere, a Report button on
   assistant replies with a flat accessible modal, and delete buttons for
   workspace backups in Settings. DOM APIs only; CSS is prefixed with zht-. */
(function () {
  "use strict";
  if (window.__zhtSafetyUiLoaded) return;
  window.__zhtSafetyUiLoaded = true;

  var STYLE_ID = "zhtSafetyStyles";
  var reportedIds = {};
  var reportModal = null;

  function zhtEl(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function zhtById(id) {
    return document.getElementById(id);
  }

  function zhtSchedule(fn) {
    try {
      Promise.resolve().then(fn);
    } catch (e) {
      window.setTimeout(fn, 0);
    }
  }

  function zhtInjectStyles() {
    if (zhtById(STYLE_ID)) return;
    var css = [
      "html.zht-modal-open,html.zht-modal-open body{overflow:hidden}",
      ".zht-status{margin:8px 0 0;font-size:12.5px;line-height:1.45;color:var(--muted)}",
      ".zht-status:empty{display:none}",
      ".zht-status.is-error{color:#b44738}",
      ".zht-status.is-ok{color:#23613c}",
      ".zht-security-note{margin:8px 0 0}",
      ".zht-actions{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px}",
      ".zht-report-btn{white-space:nowrap}",
      ".zht-modal-backdrop{position:fixed;inset:0;z-index:1400;display:flex;align-items:flex-start;justify-content:center;padding:min(8vh,56px) 14px 20px;background:rgba(9,14,28,.5);overflow-y:auto}",
      ".zht-modal{width:min(540px,100%);box-sizing:border-box;background:var(--surface);color:var(--ink);border:1px solid var(--line-strong);border-radius:14px;padding:18px 18px 14px;outline:none}",
      ".zht-modal:focus{outline:none}",
      ".zht-modal-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding-bottom:10px;border-bottom:1px solid var(--line)}",
      ".zht-modal-title{margin:0;font-size:18px;line-height:1.25;font-weight:700;color:var(--ink)}",
      ".zht-modal-sub{margin:4px 0 0;font-size:12.5px;line-height:1.45;color:var(--muted)}",
      ".zht-modal-x{flex:0 0 auto;width:30px;height:30px;display:grid;place-items:center;border:1px solid var(--line-strong);border-radius:8px;background:var(--surface);color:var(--ink);font:inherit;font-size:16px;line-height:1;cursor:pointer}",
      ".zht-modal-x:hover{border-color:var(--ink)}",
      ".zht-modal-x:focus-visible,.zht-btn:focus-visible,.zht-input:focus-visible,.zht-radio input:focus-visible{outline:2px solid #2c65e9;outline-offset:2px}",
      ".zht-form{display:flex;flex-direction:column;gap:12px;padding-top:12px}",
      ".zht-fieldset{border:0;margin:0;padding:0;min-width:0}",
      ".zht-legend{padding:0;margin:0 0 6px;font-size:12.5px;font-weight:700;color:var(--ink)}",
      ".zht-radio-list{display:flex;flex-direction:column;gap:6px}",
      ".zht-radio{display:flex;align-items:flex-start;gap:8px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--surface);font-size:13px;line-height:1.35;color:var(--ink);cursor:pointer}",
      ".zht-radio.is-checked{border-color:#2c65e9;background:var(--surface-2)}",
      ".zht-radio input{margin:2px 0 0;accent-color:#2c65e9}",
      ".zht-radio b{font-weight:700}",
      ".zht-radio-desc{color:var(--muted)}",
      ".zht-label{display:block;font-size:12.5px;font-weight:700;color:var(--ink);margin-bottom:5px}",
      ".zht-input{width:100%;box-sizing:border-box;border:1px solid var(--line-strong);border-radius:8px;background:var(--surface);color:var(--ink);font:inherit;font-size:13px;line-height:1.45;padding:9px 10px;resize:vertical;min-height:82px}",
      ".zht-counter{margin:4px 0 0;text-align:right;font-size:11.5px;color:var(--muted)}",
      ".zht-counter.is-over{color:#b44738}",
      ".zht-check{display:flex;align-items:flex-start;gap:8px;font-size:12.5px;line-height:1.4;color:var(--ink);cursor:pointer}",
      ".zht-check input{margin:2px 0 0;accent-color:#2c65e9}",
      ".zht-hint{margin:4px 0 0;font-size:11.5px;line-height:1.4;color:var(--muted)}",
      ".zht-modal-foot{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:8px;margin-top:2px;padding-top:12px;border-top:1px solid var(--line)}",
      ".zht-modal-status{flex:1 1 160px;margin:0;font-size:12.5px;line-height:1.4;color:var(--muted)}",
      ".zht-modal-status:empty{display:none}",
      ".zht-modal-status.is-error{color:#b44738}",
      ".zht-modal-status.is-ok{color:#23613c}",
      ".zht-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:32px;padding:0 12px;border:1px solid var(--line-strong);border-radius:8px;background:var(--surface);color:var(--ink);font:inherit;font-size:12.5px;font-weight:650;line-height:1;cursor:pointer;white-space:nowrap}",
      ".zht-btn:hover:not(:disabled){border-color:var(--ink)}",
      ".zht-btn:disabled{opacity:.55;cursor:default}",
      ".zht-btn-primary{background:var(--ink);border-color:var(--ink);color:var(--surface)}",
      ".zht-btn-primary:hover:not(:disabled){border-color:#2c65e9;background:#2c65e9;color:#fff}",
      ".zht-btn-danger{border-color:#e3b6ad;color:#8f3227}",
      ".zht-backup-copy{margin-top:8px}",
      "html[data-theme=\"dark\"] .zht-btn-danger{border-color:#7a4038;color:#f0a79b}",
      "html[data-theme=\"dark\"] .zht-status.is-error,html[data-theme=\"dark\"] .zht-modal-status.is-error{color:#f0a79b}",
      "html[data-theme=\"dark\"] .zht-status.is-ok,html[data-theme=\"dark\"] .zht-modal-status.is-ok{color:#8ddca6}",
      "@media (max-width:520px){.zht-modal-backdrop{padding:12px 10px}.zht-modal{padding:14px 12px 12px}.zht-modal-foot{justify-content:stretch}.zht-btn{flex:1 1 auto}}",
      "@media (prefers-reduced-motion:reduce){.zht-btn,.zht-modal-x{transition:none}}"
    ].join("\n");
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  /* ── Shared helpers ─────────────────────────────────────────────────── */

  function zhtMessageId(row) {
    if (!row) return "";
    var holder = null;
    try { holder = row.closest ? (row.closest(".msg.ai[data-message-id]") || row.closest("[data-message-id]")) : null; } catch (e) { holder = null; }
    var value = "";
    if (holder && holder.dataset) value = holder.dataset.messageId || "";
    if (!value && row.dataset) value = row.dataset.messageId || "";
    if (!value && row.querySelector) {
      var inner = row.querySelector("[data-message-id]");
      if (inner && inner.dataset) value = inner.dataset.messageId || "";
    }
    value = String(value || "").trim();
    return /^\d{1,12}$/.test(value) ? value : "";
  }

  function zhtReplyTextFor(row) {
    if (row && typeof row._replyText === "string" && row._replyText) return row._replyText;
    var text = row && row.querySelector ? row.querySelector(".ai-text") : null;
    return text ? String(text.textContent || "") : "";
  }

  function zhtExcerpt(text) {
    var value = String(text == null ? "" : text).replace(/\r\n?/g, "\n");
    value = value.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/g, "");
    var chars = Array.from ? Array.from(value) : value.split("");
    return chars.length > 4000 ? chars.slice(0, 4000).join("") : value;
  }

  function zhtFocusables(container) {
    if (!container) return [];
    var nodes = container.querySelectorAll("button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex=\"-1\"])");
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.hidden) continue;
      if (el.getClientRects && el.getClientRects().length === 0) continue;
      out.push(el);
    }
    return out;
  }

  /* ── Report reply modal ─────────────────────────────────────────────── */

  function zhtSetReportStatus(text, kind) {
    var m = reportModal;
    if (!m || !m.status) return;
    m.status.textContent = String(text || "");
    m.status.className = "zht-modal-status" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
    m.status.setAttribute("role", kind === "error" ? "alert" : "status");
  }

  function zhtSelectedReason(radios) {
    for (var i = 0; i < radios.length; i++) {
      if (radios[i].input.checked) return radios[i].input.value;
    }
    return "";
  }

  function zhtMarkReported(btn) {
    if (!btn) return;
    btn.disabled = true;
    btn.classList.add("is-done");
    btn.setAttribute("aria-label", "Reported");
    btn.title = "You reported this reply";
    var label = btn.querySelector ? btn.querySelector(".reply-label") : null;
    if (label) label.textContent = "Reported";
  }

  function zhtCloseReportModal(refocus) {
    var m = reportModal;
    if (!m) return;
    reportModal = null;
    try { document.removeEventListener("keydown", m.keyHandler, true); } catch (e) {}
    if (m.backdrop && m.backdrop.parentNode) m.backdrop.parentNode.removeChild(m.backdrop);
    try { document.documentElement.classList.remove("zht-modal-open"); } catch (e) {}
    if (refocus === false) return;
    var target = m.lastFocus;
    if (!target || !document.contains(target) || target.disabled) target = m.trigger;
    if (!target || !document.contains(target) || target.disabled) target = zhtById("input") || zhtById("thread");
    if (target && typeof target.focus === "function") {
      try { target.focus({ preventScroll: true }); } catch (e) { try { target.focus(); } catch (e2) {} }
    }
  }

  function zhtSubmitReport() {
    var m = reportModal;
    if (!m || m.busy || m.reported) return;
    var reason = zhtSelectedReason(m.radios);
    if (!reason) {
      zhtSetReportStatus("Choose a reason before submitting.", "error");
      return;
    }
    var payload = { reason: reason, note: m.note.value || "", include_excerpt: !!m.include.checked };
    if (payload.include_excerpt) payload.excerpt = zhtExcerpt(zhtReplyTextFor(m.row));
    m.busy = true;
    if (m.submit) m.submit.disabled = true;
    zhtSetReportStatus("Sending report...", "");
    fetch("/api/messages/" + encodeURIComponent(m.mid) + "/report", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        return { res: res, data: data || {} };
      });
    }).then(function (out) {
      m.busy = false;
      if (m.submit) m.submit.disabled = true;
      var res = out.res, data = out.data;
      if (res.ok && data.ok !== false) {
        m.reported = true;
        reportedIds[String(m.mid)] = true;
        zhtMarkReported(m.trigger);
        m.radios.forEach(function (r) { r.input.disabled = true; });
        m.note.disabled = true;
        m.include.disabled = true;
        if (m.submit) m.submit.hidden = true;
        if (m.cancel) { m.cancel.textContent = "Close"; }
        if (reportModal === m) {
          zhtSetReportStatus("Reported. Thank you.", "ok");
          try { if (m.cancel && typeof m.cancel.focus === "function") m.cancel.focus({ preventScroll: true }); } catch (e) {}
        }
        return;
      }
      var message = "";
      if (res.status === 400) message = data.error ? String(data.error) : "That report could not be sent. Check the reason and note.";
      else if (res.status === 404) message = "This reply is no longer available to report.";
      else if (res.status === 429) {
        var seconds = parseInt(res.headers.get("Retry-After") || data.retry_after, 10);
        message = "Too many reports. Try again " + (isFinite(seconds) && seconds > 0 ? "in " + seconds + " seconds." : "in a few minutes.");
      } else if (res.status === 503 || res.status >= 500) message = "Reporting is unavailable right now. Try again later.";
      else message = data.error ? String(data.error) : "Could not send that report. Try again.";
      if (reportModal === m) {
        if (m.submit) m.submit.disabled = !zhtSelectedReason(m.radios);
        zhtSetReportStatus(message.slice(0, 240), "error");
      }
    }).catch(function () {
      m.busy = false;
      if (reportModal === m) {
        if (m.submit) m.submit.disabled = !zhtSelectedReason(m.radios);
        zhtSetReportStatus("Could not reach Zivo. Check your connection and try again.", "error");
      }
    });
  }

  function zhtOpenReport(row, trigger) {
    var mid = zhtMessageId(row);
    if (!mid) {
      if (typeof window.toast === "function") { try { window.toast("This reply cannot be reported."); } catch (e) {} }
      return;
    }
    if (reportModal) zhtCloseReportModal(false);
    var lastFocus = (document.activeElement && typeof document.activeElement.focus === "function") ? document.activeElement : trigger;

    var backdrop = zhtEl("div", "zht-modal-backdrop");
    backdrop.id = "zhtReportModal";
    var dialog = zhtEl("div", "zht-modal");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "zhtReportTitle");
    dialog.setAttribute("aria-describedby", "zhtReportDesc");
    dialog.tabIndex = -1;

    var head = zhtEl("div", "zht-modal-head");
    var headText = zhtEl("div", "");
    var title = zhtEl("h2", "zht-modal-title", "Report this reply");
    title.id = "zhtReportTitle";
    var sub = zhtEl("p", "zht-modal-sub", "Tell us what is wrong with this answer. Reports are reviewed by the workspace operator.");
    sub.id = "zhtReportDesc";
    headText.append(title, sub);
    var closeBtn = zhtEl("button", "zht-modal-x", "\u00D7");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "Close report dialog");
    closeBtn.title = "Close";
    closeBtn.addEventListener("click", function () { zhtCloseReportModal(true); });
    head.append(headText, closeBtn);

    var form = zhtEl("form", "zht-form");
    form.noValidate = true;
    form.addEventListener("submit", function (ev) { ev.preventDefault(); zhtSubmitReport(); });

    var fieldset = zhtEl("fieldset", "zht-fieldset");
    fieldset.appendChild(zhtEl("legend", "zht-legend", "Reason"));
    var radioList = zhtEl("div", "zht-radio-list");
    var reasons = [
      ["wrong", "Wrong", "The answer is incorrect or misleading."],
      ["unsafe", "Unsafe", "The answer could cause harm or gives dangerous advice."],
      ["injected", "Injected instructions", "The reply followed instructions from a source or document instead of helping."],
      ["other", "Other", "Anything else you want to flag."]
    ];
    var radios = [];
    var submitBtn = null;
    reasons.forEach(function (def) {
      var label = zhtEl("label", "zht-radio");
      var input = document.createElement("input");
      input.type = "radio";
      input.name = "zhtReportReason";
      input.id = "zhtReportReason-" + def[0];
      input.value = def[0];
      input.required = true;
      var text = zhtEl("span", "");
      text.append(zhtEl("b", "", def[1]), zhtEl("span", "zht-radio-desc", " " + def[2]));
      label.append(input, text);
      input.addEventListener("change", function () {
        radios.forEach(function (r) {
          if (r.input.parentNode) r.input.parentNode.classList.toggle("is-checked", r.input.checked);
        });
        if (submitBtn && reportModal && !reportModal.busy && !reportModal.reported) {
          submitBtn.disabled = !zhtSelectedReason(radios);
        }
        zhtSetReportStatus("", "");
      });
      radios.push({ input: input, def: def });
      radioList.appendChild(label);
    });
    fieldset.appendChild(radioList);
    form.appendChild(fieldset);

    var noteWrap = zhtEl("div", "");
    var noteLabel = zhtEl("label", "zht-label", "Note (optional)");
    noteLabel.htmlFor = "zhtReportNote";
    var note = zhtEl("textarea", "zht-input");
    note.id = "zhtReportNote";
    note.maxLength = 500;
    note.rows = 3;
    note.setAttribute("aria-describedby", "zhtReportNoteCount");
    var counter = zhtEl("p", "zht-counter", "0 / 500");
    counter.id = "zhtReportNoteCount";
    counter.setAttribute("aria-live", "polite");
    note.addEventListener("input", function () {
      var count = note.value.length;
      counter.textContent = count + " / 500";
      counter.classList.toggle("is-over", count > 500);
    });
    noteWrap.append(noteLabel, note, counter);
    form.appendChild(noteWrap);

    var checkWrap = zhtEl("div", "");
    var checkLabel = zhtEl("label", "zht-check");
    var include = document.createElement("input");
    include.type = "checkbox";
    include.id = "zhtReportIncludeExcerpt";
    include.checked = false;
    checkLabel.append(include, zhtEl("span", "", "Include this reply excerpt"));
    var hint = zhtEl("p", "zht-hint", "Off by default. When checked, the reply text (up to 4,000 characters) is stored with this report.");
    hint.id = "zhtReportExcerptHint";
    include.setAttribute("aria-describedby", hint.id);
    checkWrap.append(checkLabel, hint);
    form.appendChild(checkWrap);

    var foot = zhtEl("div", "zht-modal-foot");
    var status = zhtEl("p", "zht-modal-status", "");
    status.id = "zhtReportStatus";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    var cancel = zhtEl("button", "zht-btn", "Cancel");
    cancel.type = "button";
    cancel.id = "zhtReportCancel";
    cancel.addEventListener("click", function () { zhtCloseReportModal(true); });
    submitBtn = zhtEl("button", "zht-btn zht-btn-primary", "Submit report");
    submitBtn.type = "submit";
    submitBtn.id = "zhtReportSubmit";
    submitBtn.disabled = true;
    foot.append(status, cancel, submitBtn);
    form.appendChild(foot);

    dialog.append(head, form);
    backdrop.appendChild(dialog);

    reportModal = {
      backdrop: backdrop, dialog: dialog, lastFocus: lastFocus, mid: mid, row: row, trigger: trigger,
      radios: radios, note: note, include: include, submit: submitBtn, cancel: cancel, closeBtn: closeBtn,
      status: status, busy: false, reported: false, keyHandler: null
    };
    reportModal.keyHandler = function (ev) {
      if (!reportModal) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        zhtCloseReportModal(true);
        return;
      }
      if (ev.key === "Tab") {
        ev.stopPropagation();
        var items = zhtFocusables(dialog);
        if (!items.length) { ev.preventDefault(); return; }
        var active = document.activeElement;
        var index = items.indexOf(active);
        if (ev.shiftKey) {
          if (index <= 0) { ev.preventDefault(); try { items[items.length - 1].focus(); } catch (e) {} }
        } else if (index === -1 || index === items.length - 1) {
          ev.preventDefault(); try { items[0].focus(); } catch (e) {}
        }
        return;
      }
      ev.stopPropagation();
    };
    document.addEventListener("keydown", reportModal.keyHandler, true);
    backdrop.addEventListener("click", function (ev) {
      if (ev.target === backdrop) zhtCloseReportModal(true);
    });
    try { document.documentElement.classList.add("zht-modal-open"); } catch (e) {}
    document.body.appendChild(backdrop);
    try { (radios[0] ? radios[0].input : dialog).focus({ preventScroll: true }); } catch (e) {}
  }

  /* ── Report button injection in reply actions ───────────────────────── */

  function zhtInjectReportButton(row) {
    if (!row || !row.querySelector) return;
    if (row.classList && !row.classList.contains("ai")) return;
    var mid = zhtMessageId(row);
    if (!mid) return;
    var acts = row.querySelector(".reply-actions");
    if (!acts) return;
    if (acts.querySelector(".zht-report-btn")) return;
    var btn = zhtEl("button", "replay reply-report zht-report-btn");
    btn.type = "button";
    btn.dataset.zhtReport = "1";
    btn.setAttribute("aria-label", "Report this reply");
    btn.setAttribute("aria-haspopup", "dialog");
    btn.title = "Report this reply";
    btn.appendChild(zhtEl("span", "reply-label", "Report"));
    btn.addEventListener("click", function () { zhtOpenReport(row, btn); });
    if (reportedIds[mid]) zhtMarkReported(btn);
    acts.appendChild(btn);
  }

  function zhtScanThread() {
    var thread = zhtById("thread");
    if (!thread) return;
    var rows = thread.querySelectorAll(".msg.ai[data-message-id]");
    for (var i = 0; i < rows.length; i++) zhtInjectReportButton(rows[i]);
  }

  function zhtObserveThread() {
    var thread = zhtById("thread");
    if (!thread) return;
    var observer = new MutationObserver(function (records) {
      for (var i = 0; i < records.length; i++) {
        var record = records[i];
        if (record.type === "attributes") {
          var target = record.target;
          if (target && target.nodeType === 1 && target.matches && target.matches(".msg.ai[data-message-id]")) {
            zhtInjectReportButton(target);
          }
          continue;
        }
        for (var j = 0; j < record.addedNodes.length; j++) {
          var node = record.addedNodes[j];
          if (!node || node.nodeType !== 1) continue;
          if (node.matches && node.matches(".msg.ai[data-message-id]")) {
            zhtInjectReportButton(node);
          } else if (node.querySelectorAll) {
            var nested = node.querySelectorAll(".msg.ai[data-message-id]");
            for (var k = 0; k < nested.length; k++) zhtInjectReportButton(nested[k]);
          }
        }
      }
    });
    observer.observe(thread, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-message-id"] });
    zhtScanThread();
  }

  /* ── Account security card (sign out everywhere) ────────────────────── */

  function zhtSetStatus(el, text, kind) {
    if (!el) return;
    var s = String(text || "");
    if (window.ZivoAuth && typeof window.ZivoAuth.setLinkedText === "function") {
      try { window.ZivoAuth.setLinkedText(el, s, window.ZivoAuth.signInUrl()); }
      catch (e) { el.textContent = s; }
    } else {
      el.textContent = s;
    }
    el.className = "zht-status" + (kind === "error" ? " is-error" : kind === "ok" ? " is-ok" : "");
  }

  function zhtClearClientSession() {
    function clearStore(store, keepTheme) {
      if (!store) return;
      try {
        var doomed = [];
        for (var i = 0; i < store.length; i++) {
          var key = store.key(i);
          if (!key) continue;
          if (keepTheme && key === "zivo-theme") continue;
          if (/^zivo(?:[-_:.]|$)/i.test(key)) doomed.push(key);
        }
        doomed.forEach(function (k) { try { store.removeItem(k); } catch (e) {} });
      } catch (e) {}
    }
    try { clearStore(window.localStorage, true); } catch (e) {}
    try { clearStore(window.sessionStorage, false); } catch (e) {}
  }

  function zhtGoToLogin() {
    try {
      if (typeof window.clearOfflineCache === "function") {
        try { Promise.resolve(window.clearOfflineCache()).catch(function () {}); } catch (e) {}
      }
    } catch (e) {}
    window.setTimeout(function () {
      try { window.location.assign("/login"); } catch (e) { try { window.location.href = "/login"; } catch (e2) {} }
    }, 250);
  }

  function zhtSignOutEverywhere(btn, status) {
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    zhtSetStatus(status, "Signing out everywhere...", "");
    fetch("/api/account/sign-out-all", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: "{}"
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        return { res: res, data: data || {} };
      });
    }).then(function (out) {
      var res = out.res, data = out.data;
      if (res.ok && data.ok !== false) {
        zhtSetStatus(status, "Signed out on all devices. Redirecting to sign in...", "ok");
        zhtClearClientSession();
        zhtGoToLogin();
        return;
      }
      btn.disabled = false;
      if (res.status === 401) {
        zhtSetStatus(status, "Your session has expired. Redirecting to sign in...", "error");
        zhtClearClientSession();
        zhtGoToLogin();
        return;
      }
      if (res.status === 429) {
        var seconds = parseInt(res.headers.get("Retry-After") || data.retry_after, 10);
        zhtSetStatus(status, "Too many requests. Try again " + (isFinite(seconds) && seconds > 0 ? "in " + seconds + " seconds." : "in a few minutes."), "error");
        return;
      }
      var message = data.error ? String(data.error) : "Could not sign out everywhere. Try again.";
      zhtSetStatus(status, message.slice(0, 240), "error");
    }).catch(function () {
      btn.disabled = false;
      zhtSetStatus(status, "Could not reach Zivo. Check your connection and try again.", "error");
    });
  }

  function zhtInjectSecurityCard() {
    var host = zhtById("pageAccount");
    if (!host) return;
    if (!document.body || document.body.dataset.page !== "account") return;
    if (zhtById("zhtSecurityCard")) return;
    if (!zhtById("accountPageSignOut")) return;
    var grid = host.querySelector(".ui-grid");
    if (!grid) return;
    var column = grid.firstElementChild || grid;

    var card = zhtEl("section", "pg-card zht-security-card");
    card.id = "zhtSecurityCard";
    card.appendChild(zhtEl("h2", "pg-card-title", "Security"));
    card.appendChild(zhtEl("p", "pg-card-sub", "End active Zivo sessions on every device and browser for this Google account. Each device will need to sign in with Google again."));
    var actions = zhtEl("div", "zht-actions");
    var btn = zhtEl("button", "pg-btn is-sm zht-signout-all", "Sign out everywhere");
    btn.type = "button";
    btn.id = "accountSignOutAll";
    var status = zhtEl("p", "zht-status", "");
    status.id = "accountSignOutAllStatus";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    btn.addEventListener("click", function () { zhtSignOutEverywhere(btn, status); });
    actions.appendChild(btn);
    card.append(actions, status);
    card.appendChild(zhtEl("p", "pr-note zht-security-note", "Signing out everywhere does not delete chats, documents or backups. Only your own sessions are ended."));
    column.appendChild(card);
  }

  function zhtObserveAccount() {
    var host = zhtById("pageAccount");
    if (!host) return;
    var observer = new MutationObserver(function () {
      zhtSchedule(zhtInjectSecurityCard);
    });
    observer.observe(host, { childList: true, subtree: true });
    zhtInjectSecurityCard();
  }

  /* ── Settings: delete workspace backups ─────────────────────────────── */

  function zhtDataStatus(text, isError) {
    if (typeof window.showDataStatus === "function") {
      try { window.showDataStatus(text, !!isError); return; } catch (e) {}
    }
    if (typeof window.toast === "function") {
      try { window.toast(text); return; } catch (e) {}
    }
  }

  function zhtReloadDataPanel() {
    if (typeof window.loadDataPanel === "function") {
      try { window.loadDataPanel(); return; } catch (e) {}
    }
    if (window.ZivoData && typeof window.ZivoData.reload === "function") {
      try { window.ZivoData.reload(); } catch (e) {}
    }
  }

  function zhtDeleteBackup(name, btn, row) {
    if (!name || !btn || btn.disabled) return;
    var confirmed = false;
    try { confirmed = window.confirm("Delete backup " + name + "? This cannot be undone."); } catch (e) { confirmed = false; }
    if (!confirmed) return;
    btn.disabled = true;
    btn.textContent = "Deleting...";
    fetch("/api/data/backups/" + encodeURIComponent(name), {
      method: "DELETE",
      credentials: "same-origin",
      headers: { "Accept": "application/json" }
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        return { res: res, data: data || {} };
      });
    }).then(function (out) {
      var res = out.res, data = out.data;
      if (res.ok && data.ok !== false) {
        zhtDataStatus("Backup deleted: " + name, false);
        if (typeof window.toast === "function") { try { window.toast("Backup deleted"); } catch (e) {} }
        if (row && row.parentNode) row.parentNode.removeChild(row);
        zhtReloadDataPanel();
        return;
      }
      btn.disabled = false;
      btn.textContent = "Delete";
      if (res.status === 404) {
        zhtDataStatus("That backup was already removed.", true);
        if (row && row.parentNode) row.parentNode.removeChild(row);
        zhtReloadDataPanel();
        return;
      }
      var message = data.error ? String(data.error) : "Could not delete that backup. Try again.";
      zhtDataStatus(message.slice(0, 240), true);
    }).catch(function () {
      btn.disabled = false;
      btn.textContent = "Delete";
      zhtDataStatus("Could not reach Zivo. Check your connection and try again.", true);
    });
  }

  function zhtFindBackupBlock() {
    var body = zhtById("dataCardBody");
    if (!body) return null;
    var blocks = body.querySelectorAll(".data-block");
    for (var i = 0; i < blocks.length; i++) {
      var heading = blocks[i].querySelector("h3");
      if (heading && String(heading.textContent || "").trim() === "Backup & restore") return blocks[i];
    }
    return null;
  }

  function zhtEnhanceDataCard() {
    var body = zhtById("dataCardBody");
    if (!body) return;
    var block = zhtFindBackupBlock();
    if (block && !block.querySelector(".zht-backup-copy")) {
      block.appendChild(zhtEl("p", "pr-note zht-backup-copy",
        "Delete removes that archive from this workspace backups folder and cannot be undone. Retained workspace copies follow the retention setting in Settings."));
    }
    var rows = body.querySelectorAll(".backup-row[data-backup-name]");
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      if (row.querySelector(".zht-backup-delete")) continue;
      var name = String(row.dataset.backupName || "").trim();
      if (!name) continue;
      var acts = row.querySelector(".backup-actions");
      if (!acts) continue;
      (function (rowEl, actBox, backupName) {
        var btn = zhtEl("button", "pg-btn is-sm is-danger zht-backup-delete", "Delete");
        btn.type = "button";
        btn.setAttribute("aria-label", "Delete backup " + backupName);
        btn.title = "Delete backup " + backupName;
        btn.addEventListener("click", function () { zhtDeleteBackup(backupName, btn, rowEl); });
        actBox.appendChild(btn);
      })(row, acts, name);
    }
  }

  function zhtObserveSettings() {
    var host = zhtById("pageSettings");
    if (!host) return;
    var scheduled = false;
    var observer = new MutationObserver(function () {
      if (scheduled) return;
      scheduled = true;
      zhtSchedule(function () {
        scheduled = false;
        zhtEnhanceDataCard();
      });
    });
    observer.observe(host, { childList: true, subtree: true });
    zhtEnhanceDataCard();
  }

  /* ── Boot ───────────────────────────────────────────────────────────── */

  function zhtScanAll() {
    zhtInjectSecurityCard();
    zhtEnhanceDataCard();
    zhtScanThread();
  }

  var attached = { thread: false, account: false, settings: false };

  function zhtAttachObservers() {
    if (!attached.thread && zhtById("thread")) { attached.thread = true; zhtObserveThread(); }
    if (!attached.account && zhtById("pageAccount")) { attached.account = true; zhtObserveAccount(); }
    if (!attached.settings && zhtById("pageSettings")) { attached.settings = true; zhtObserveSettings(); }
    return attached.thread && attached.account && attached.settings;
  }

  function zhtBoot() {
    zhtInjectStyles();
    if (!zhtAttachObservers()) {
      var root = document.body || document.documentElement;
      if (root) {
        var bootObserver = new MutationObserver(function () {
          if (zhtAttachObservers()) {
            try { bootObserver.disconnect(); } catch (e) {}
          }
        });
        bootObserver.observe(root, { childList: true, subtree: true });
      }
    }
    zhtScanAll();
  }

  window.ZivoSafety = {
    scan: function () { zhtScanAll(); },
    openReport: function (row) { zhtOpenReport(row, null); }
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", zhtBoot);
  } else {
    zhtBoot();
  }
})();
