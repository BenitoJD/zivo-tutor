/* Zivo simple study chatbot surface.
 *
 * Chat is the product: clear answer first, then a quiet "Make it stick" rail and
 * endless "What next?" questions. Tools stay in the Tools area. Voice input is
 * opt-in via the composer mic; spoken replies are opt-in via the top Speak replies
 * toggle. This module only changes the learner-facing surface; every backend and
 * tool capability stays intact.
 */
(function () {
  'use strict';

  try { localStorage.setItem('zivo-starter-dismissed', '1'); } catch (e) {}

  var SPEAK_KEY = 'zivo-speak-replies';
  var speakReplies = false;
  try { speakReplies = localStorage.getItem(SPEAK_KEY) === '1'; } catch (e) {}

  var nextCache = {};
  var currentAudio = null;
  var currentAudioUrl = null;
  var speechRunSeq = 0;
  var speechRun = null;
  var micRecorder = null;
  var micStream = null;
  var micChunks = [];
  var micBusy = false;
  var micLive = null;
  var micBlobBaseText = '';
  var micBlobLang = 'en';
  var micSendAfter = false;
  var micTranscribing = false;
  var zsSetObserver = null;
  var zsSetEnhanceTimer = 0;
  var activeOverlay = null;
  var overlayKeyHandler = null;

  function $(id) { return document.getElementById(id); }
  function qs(sel, root) { return (root || document).querySelector(sel); }
  function qsa(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function txt(node, s) { if (node) node.textContent = s; }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === 'text') node.textContent = attrs[k];
        else if (k === 'html') node.innerHTML = attrs[k];
        else if (k === 'class') node.className = attrs[k];
        else if (k.indexOf('on') === 0 && typeof attrs[k] === 'function') node.addEventListener(k.slice(2), attrs[k]);
        else if (attrs[k] !== null && attrs[k] !== undefined && attrs[k] !== false) node.setAttribute(k, attrs[k] === true ? '' : String(attrs[k]));
      });
    }
    (children || []).forEach(function (c) {
      if (c === null || c === undefined || c === false) return;
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return node;
  }

  function icon(kind) {
    var paths = {
      chat: '<path d="M4.5 7.2A3.2 3.2 0 0 1 7.7 4h8.6a3.2 3.2 0 0 1 3.2 3.2v5.6a3.2 3.2 0 0 1-3.2 3.2h-3.9l-4.2 3.1V16H7.7a3.2 3.2 0 0 1-3.2-3.2V7.2Z"/><path d="M8.6 8.1h6.8M8.6 11h4.4"/>',
      review: '<path d="M4.5 12a7.5 7.5 0 1 1 2.2 5.3"/><path d="M4.2 17.2v-4.6h4.6"/><path d="M9 12.2l2.1 2.1 4-4.4"/>',
      tools: '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>',
      settings: '<circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M5.9 5.9l1.4 1.4M16.7 16.7l1.4 1.4M18.1 5.9l-1.4 1.4M7.3 16.7l-1.4 1.4"/>',
      mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3M8.5 21h7"/>',
      speaker: '<path d="M4.5 9.5v5h3.2L12 18V6L7.7 9.5H4.5Z"/><path d="M15.4 9.2a4 4 0 0 1 0 5.6"/><path d="M17.8 6.8a7.4 7.4 0 0 1 0 10.4"/>',
      'speaker-off': '<path d="M4.5 9.5v5h3.2L12 18V6L7.7 9.5H4.5Z"/><path d="M15.6 9.6l4.4 5.2M20 9.6l-4.4 5.2"/>',
      tag: '<path d="M20.4 13.4 13.4 20.4a2 2 0 0 1-2.8 0L3.6 13.4V3.6h9.8l7 7a2 2 0 0 1 0 2.8Z"/><circle cx="7.9" cy="7.9" r="1.2"/>',
      mcq: '<circle cx="6.5" cy="8" r="1.25" fill="currentColor" stroke="none"/><circle cx="6.5" cy="16" r="1.25" fill="currentColor" stroke="none"/><path d="M10.5 8H19M10.5 16H19"/>',
      slash: '<path d="M5 5l14 14"/>'
    };
    return '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + (paths[kind] || paths.chat) + '</svg>';
  }

  function readJson(res) {
    return res.json().catch(function () { return {}; }).then(function (body) {
      if (!res.ok) throw new Error((body && body.error) || ('Request failed (' + res.status + ')'));
      return body;
    });
  }

  function postJson(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    }).then(readJson);
  }

  function tr(key, fallback, vars) {
    try {
      if (window.ZivoI18n && typeof window.ZivoI18n.t === 'function') {
        var out = window.ZivoI18n.t(key, fallback, vars);
        if (out != null) return String(out);
      }
    } catch (e) {}
    var s = fallback == null ? key : String(fallback);
    if (vars) s = s.replace(/\{(\w+)\}/g, function (m, k) { return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m; });
    return s;
  }

  function toast(message) {
    try { if (typeof window.toast === 'function') { window.toast(message); return; } } catch (e) {}
    try {
      var t = $('toast');
      if (!t) return;
      t.textContent = message;
      t.classList.add('show');
      clearTimeout(t._zsTimer);
      t._zsTimer = setTimeout(function () { t.classList.remove('show'); }, 3600);
    } catch (e) {}
  }

  /* ── Shell: minimal sidebar + topbar ───────────────────────────────── */

  function goPage(page) {
    try {
      if (typeof window.navigatePage === 'function') { window.navigatePage(page); return; }
    } catch (e) {}
    var btn = document.querySelector('.side-nav-item[data-page-link="' + page + '"]');
    if (btn) btn.click();
  }

  function closeSidebarOverlays() {
    try { if (typeof window.closeDrawer === 'function') window.closeDrawer(); } catch (e) {}
    try { if (typeof window.ZivoCloseAllOverlays === 'function') window.ZivoCloseAllOverlays(''); } catch (e) {}
  }

  function startNewChat() {
    closeSidebarOverlays();
    if (activeOverlay) closeOverlay();
    stopSpeaking();
    try {
      if (document.body && document.body.dataset.page && document.body.dataset.page !== 'tutor') goPage('tutor');
    } catch (e) {}
    try {
      if (typeof window.newChat === 'function') { window.newChat(); return; }
    } catch (e) {}
    goPage('tutor');
  }

  function isFirstRun() {
    var page = (document.body && document.body.dataset && document.body.dataset.page) || 'tutor';
    if (page !== 'tutor') return false;
    var welcome = $('welcome');
    if (!welcome || welcome.hidden) return false;
    var thread = $('thread');
    if (thread && thread.querySelector('.msg')) return false;
    // Saved conversations are not a first run. Keep the history sidebar visible
    // whenever there is something to come back to.
    var list = $('historyList');
    if (list && list.querySelector('.history-item')) return false;
    try {
      if (Array.isArray(historySessions) && historySessions.length > 0) return false;
    } catch (e) {}
    return true;
  }

  function syncFirstRunState() {
    var first = isFirstRun();
    if (document.body) document.body.classList.toggle('zs-first-run', first);
    var welcome = $('welcome');
    var wrap = qs('.composer-wrap');
    if (!welcome || !wrap) return;
    if (first && wrap.parentNode !== welcome) {
      welcome.appendChild(wrap);
      wrap.classList.add('zs-in-welcome');
      updateComposerHeight();
    } else if (!first && wrap.classList.contains('zs-in-welcome')) {
      wrap.classList.remove('zs-in-welcome');
      document.body.appendChild(wrap);
      updateComposerHeight();
    }
  }

  function buildSidebar() {
    var side = $('historySidebar');
    if (!side || side.dataset.zsBuilt === '1') return;
    side.dataset.zsBuilt = '1';
    var newBtn = $('sidebarNewChat');
    var reviewBtn = $('reviewOpenBtn');
    var toolsBtn = $('sideNavToolsBtn');
    var head = side.querySelector('.history-head');
    if (!head || !newBtn) return;

    var top = el('div', { class: 'zs-side-top' });
    newBtn.classList.add('zs-new-chat');
    top.appendChild(newBtn);

    var nav = el('nav', { class: 'zs-side-nav', 'aria-label': 'Study actions' });

    var chatLabel = tr('shell.chat', 'Chat');
    var chatBtn = el('button', {
      type: 'button', class: 'zs-side-row zs-side-row-chat', id: 'zsChatRow',
      'aria-label': chatLabel, title: chatLabel,
      onclick: function () { closeSidebarOverlays(); goPage('tutor'); }
    }, [
      el('span', { class: 'zs-side-art zs-side-ico', 'aria-hidden': 'true', html: icon('chat') }),
      el('span', { class: 'zs-side-label', text: chatLabel })
    ]);
    nav.appendChild(chatBtn);

    if (reviewBtn) {
      var reviewLabel = tr('shell.review', 'Review');
      var label = reviewBtn.querySelector('.review-open-label');
      if (label) label.textContent = reviewLabel;
      reviewBtn.classList.remove('zav-loop-btn', 'zav-loop-review');
      reviewBtn.classList.add('zs-side-row');
      reviewBtn.setAttribute('aria-label', reviewLabel);
      nav.appendChild(reviewBtn);
    }

    if (toolsBtn) {
      var toolsLabel = tr('shell.tools', 'Tools');
      var tLabel = toolsBtn.querySelector('.side-nav-launcher-label');
      if (tLabel) tLabel.textContent = toolsLabel;
      toolsBtn.classList.add('zs-side-row');
      toolsBtn.setAttribute('aria-label', toolsLabel);
      toolsBtn.setAttribute('title', toolsLabel);
      nav.appendChild(toolsBtn);
    }

    var settingsLabel = tr('shell.settings', 'Settings');
    var settingsBtn = el('button', {
      type: 'button', class: 'zs-side-row', id: 'zsSettingsBtn',
      'aria-label': settingsLabel, title: settingsLabel,
      onclick: function () { closeSidebarOverlays(); goPage('settings'); }
    }, [
      el('span', { class: 'zs-side-art', 'aria-hidden': 'true' }, [
        el('img', { src: '/site/assets/tools/settings.svg', alt: '', width: '560', height: '420', decoding: 'async' })
      ]),
      el('span', { class: 'zs-side-label', text: settingsLabel })
    ]);
    nav.appendChild(settingsBtn);
    var newChatLabel = newBtn.querySelector('.history-new-label');
    if (newChatLabel) newChatLabel.textContent = tr('shell.newChat', 'New chat');
    newBtn.setAttribute('aria-label', tr('shell.newChat', 'New chat'));

    head.insertAdjacentElement('afterend', top);
    top.insertAdjacentElement('afterend', nav);

    var wrap = side.querySelector('.history-new-wrap');
    if (wrap) wrap.hidden = true;
    var oldNav = $('sideNav');
    if (oldNav) oldNav.hidden = true;
    var dl = $('zavDailyLoop');
    if (dl && dl.parentNode) dl.remove();
    var profilePrompt = $('profilePrompt');
    if (profilePrompt) profilePrompt.hidden = true;
  }

  function buildTopbar() {
    var top = document.querySelector('.topbar');
    if (!top || top.dataset.zsBuilt === '1') return;
    top.dataset.zsBuilt = '1';
    var right = top.querySelector('.top-right');
    if (!right) return;
    if (!$('zsMcqLink')) {
      right.appendChild(el('a', {
        id: 'zsMcqLink', class: 'zs-mcq-link', href: '/mcq/',
        'aria-label': 'Open MCQ practice', title: 'Open MCQ practice'
      }, [
        el('span', { class: 'zs-mcq-ico', 'aria-hidden': 'true', html: icon('mcq') }),
        el('span', { class: 'zs-mcq-label', text: 'MCQ' })
      ]));
    }
    if (!$('zsNewChatBtn')) {
      var ncLabel = tr('shell.newChat', 'New chat');
      var newBtn = el('button', {
        type: 'button', id: 'zsNewChatBtn', class: 'zs-top-newchat',
        'aria-label': ncLabel, title: ncLabel,
        onclick: startNewChat
      }, [
        el('span', { 'aria-hidden': 'true', html: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>' })
      ]);
      right.appendChild(newBtn);
    }
    var raLabel = tr('shell.readAloud', 'Read aloud');
    var btn = el('button', {
      type: 'button', id: 'zsSpeakBtn', class: 'zs-speak-btn',
      'aria-pressed': speakReplies ? 'true' : 'false',
      'aria-label': raLabel,
      title: raLabel,
      onclick: toggleSpeakReplies
    }, [
      el('span', { class: 'zs-speak-ico', 'aria-hidden': 'true', html: icon('speaker-off') }),
      el('span', { class: 'zs-speak-label', text: raLabel }),
      el('span', { class: 'zs-speak-switch', 'aria-hidden': 'true' }, [
        el('span', { class: 'zs-speak-knob' })
      ])
    ]);
    right.appendChild(btn);
    updateSpeakButton();
  }

  function toggleSpeakReplies() {
    speakReplies = !speakReplies;
    try { localStorage.setItem(SPEAK_KEY, speakReplies ? '1' : '0'); } catch (e) {}
    updateSpeakButton();
    if (speakReplies) {
      try { if (window.ZivoClientTTS && ZivoClientTTS.available() && typeof ZivoClientTTS.warmup === 'function') ZivoClientTTS.warmup().catch(function () {}); } catch (e) {}
    } else {
      stopSpeaking();
    }
    toast(speakReplies ? 'Zivo will read new answers aloud.' : 'Answers will stay text only.');
  }

  function updateSpeakButton() {
    var btn = $('zsSpeakBtn');
    if (btn) {
      var raLabel = tr('shell.readAloud', 'Read aloud');
      btn.setAttribute('aria-pressed', speakReplies ? 'true' : 'false');
      btn.setAttribute('aria-label', raLabel);
      btn.title = raLabel;
      var lab = btn.querySelector('.zs-speak-label');
      if (lab) lab.textContent = raLabel;
      var ico = btn.querySelector('.zs-speak-ico');
      if (ico) ico.innerHTML = icon(speakReplies ? 'speaker' : 'speaker-off');
    }
    syncSettingsSpeakRow();
  }

  function updateWelcomeCopy() {
    var sub = qs('#welcome .welcome-sub');
    if (sub) sub.textContent = tr('shell.welcomeSub', 'Type a question or tap the orb to talk.');
    var h1 = qs('#welcome h1');
    if (h1) {
      h1.innerHTML = tr('shell.welcomeTitle', 'What do you want to <em>learn?</em>');
      h1.dataset.zsCopy = '1';
    }
    var orb = $('heroOrbBtn');
    if (orb) {
      var orbLabel = tr('shell.orbCaption', 'Tap to talk');
      orb.setAttribute('aria-label', orbLabel);
      orb.title = orbLabel;
      if (!$('zsOrbCaption')) {
        var cap = el('p', { id: 'zsOrbCaption', class: 'zs-orb-caption', text: orbLabel });
        if (orb.parentNode) orb.parentNode.insertBefore(cap, orb.nextSibling);
      } else {
        var existingCap = $('zsOrbCaption');
        if (existingCap) existingCap.textContent = orbLabel;
      }
    }
    var sug = qs('#welcome .welcome-suggestions');
    if (sug && !sug.dataset.zsPlain) {
      sug.dataset.zsPlain = '1';
      var chips = [
        {
          text: 'Why is the sky blue?', tone: 'sky',
          svg: '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3.6"/><path d="M12 3.4v2.2M12 18.4v2.2M3.4 12h2.2M18.4 12h2.2M5.9 5.9l1.6 1.6M16.5 16.5l1.6 1.6M18.1 5.9l-1.6 1.6M7.5 16.5l-1.6 1.6"/></svg>'
        },
        {
          text: 'Teach me basic Spanish', tone: 'lang',
          svg: '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 7A3 3 0 0 1 7.5 4h9A3 3 0 0 1 19.5 7v5.4a3 3 0 0 1-3 3H12l-4.2 3.2v-3.2H7.5a3 3 0 0 1-3-3V7Z"/><path d="M8.5 8.5h7M8.5 11.6h4.4"/></svg>'
        },
        {
          text: 'Quiz me on animals', tone: 'quiz',
          svg: '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.1" cy="9.2" r="1.5"/><circle cx="11.7" cy="6.8" r="1.5"/><circle cx="16.4" cy="9.2" r="1.5"/><path d="M7.3 15.4c0-2.2 2.1-4 4.7-4s4.7 1.8 4.7 4c0 1.8-1.5 3.1-3.4 3.1-.5 0-.9-.2-1.3-.2s-.8.2-1.3.2c-1.9 0-3.4-1.3-3.4-3.1Z"/></svg>'
        }
      ];
      var arrow = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h13M13 6.5l5.5 5.5L13 17.5"/></svg>';
      var keep = qsa('.suggestion', sug);
      keep.forEach(function (b, i) {
        if (i >= chips.length) { b.remove(); return; }
        qsa('.sug-art', b).forEach(function (art) { art.remove(); });
        var chip = chips[i];
        b.textContent = '';
        b.appendChild(el('span', { class: 'zs-sug-ico is-' + chip.tone, 'aria-hidden': 'true', html: chip.svg }));
        b.appendChild(el('span', { class: 'zs-sug-text', text: chip.text }));
        b.appendChild(el('span', { class: 'zs-sug-arrow', 'aria-hidden': 'true', html: arrow }));
        b.dataset.zsAsk = chip.text;
        b.setAttribute('aria-label', 'Ask: ' + chip.text);
      });
    }
  }

  function hookHeroOrb() {
    var orb = $('heroOrbBtn');
    if (!orb || orb.dataset.zsOrb === '1') return;
    orb.dataset.zsOrb = '1';
    orb.setAttribute('aria-label', tr('shell.orbCaption', 'Tap to talk'));
    orb.title = tr('shell.orbCaption', 'Tap to talk');
    // Capture phase runs before the legacy orb listener, keeping the calm study shell
    // instead of entering the retired full-screen voice room.
    orb.addEventListener('click', function (ev) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      toggleMicDictation();
    }, true);
  }

  function syncComposerSlot() {
    var comp = qs('.composer');
    if (!comp) return;
    var input = $('input');
    var hasText = !!(input && String(input.value || '').trim());
    comp.classList.toggle('zs-has-text', hasText);
  }

  function buildComposer() {
    var comp = qs('.composer');
    if (!comp || comp.dataset.zsBuilt === '1') return;
    comp.dataset.zsBuilt = '1';
    var sendBtn = $('sendBtn');
    var mic = el('button', {
      type: 'button', id: 'zsMicBtn', class: 'zs-mic', 'aria-label': 'Talk to Zivo',
      'aria-pressed': 'false', title: 'Talk to Zivo',
      onclick: toggleMicDictation
    }, [
      el('span', { class: 'zs-mic-ico', 'aria-hidden': 'true', html: icon('mic') })
    ]);
    if (sendBtn && sendBtn.parentNode === comp) comp.insertBefore(mic, sendBtn);
    else comp.appendChild(mic);
    var input = $('input');
    if (input) {
      input.addEventListener('input', syncComposerSlot);
      input.addEventListener('change', syncComposerSlot);
    }
    var uploadBtn = comp.querySelector('[data-zivo-upload-btn]');
    if (uploadBtn) {
      uploadBtn.setAttribute('aria-label', 'Add a file');
      uploadBtn.title = 'Add a file';
    }
    ensureMicLiveBar();
    syncComposerSlot();
    updateMicIdlePlaceholder();
    // The plus button opens the file picker directly in the simple shell.
    if (uploadBtn && !uploadBtn.dataset.zsDirect) {
      uploadBtn.dataset.zsDirect = '1';
      uploadBtn.addEventListener('click', function (ev) {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        try {
          if (window.ZivoUpload && typeof window.ZivoUpload.openFilePicker === 'function') {
            window.ZivoUpload.openFilePicker();
            return;
          }
        } catch (e) {}
        var fi = comp.querySelector('.zivo-upload-input');
        if (fi) { try { fi.click(); } catch (e) {} }
      }, true);
    }
  }

  function showMicNotice(message) {
    var wrap = qs('.composer-wrap');
    if (!wrap) { toast(message); return; }
    var box = $('zsMicNotice');
    if (!box) {
      box = el('div', { id: 'zsMicNotice', class: 'zs-mic-notice', hidden: true, role: 'status', 'aria-live': 'polite' }, [
        el('span', { class: 'zs-mic-notice-text' }),
        el('button', { type: 'button', class: 'zs-mic-notice-x', 'aria-label': 'Dismiss', text: '×', onclick: hideMicNotice })
      ]);
      var comp = wrap.querySelector('.composer');
      if (comp) wrap.insertBefore(box, comp);
      else wrap.appendChild(box);
    }
    var t = box.querySelector('.zs-mic-notice-text');
    if (t) t.textContent = message;
    box.hidden = false;
    clearTimeout(box._zsTimer);
    box._zsTimer = setTimeout(hideMicNotice, 9000);
  }

  function hideMicNotice() {
    var box = $('zsMicNotice');
    if (box) { box.hidden = true; clearTimeout(box._zsTimer); }
  }

  function updateMicIdlePlaceholder() {
    var input = $('input');
    if (input && !micRecorder && !micLive && !micBusy) input.placeholder = input.getAttribute('data-zs-placeholder') || tr('composer.placeholder', 'Ask anything…');
  }

  function refreshShellCopy() {
    updateWelcomeCopy();
    updateSpeakButton();
    var nc = $('zsNewChatBtn');
    if (nc) {
      var ncLabel = tr('shell.newChat', 'New chat');
      nc.setAttribute('aria-label', ncLabel); nc.title = ncLabel;
    }
    var chat = $('zsChatRow');
    if (chat) {
      var chatLabel = tr('shell.chat', 'Chat');
      chat.setAttribute('aria-label', chatLabel); chat.title = chatLabel;
      var cl = chat.querySelector('.zs-side-label'); if (cl) cl.textContent = chatLabel;
    }
    var review = $('reviewOpenBtn');
    if (review) {
      var reviewLabel = tr('shell.review', 'Review');
      var rl = review.querySelector('.review-open-label'); if (rl) rl.textContent = reviewLabel;
      review.setAttribute('aria-label', reviewLabel);
    }
    var toolsBtn = $('sideNavToolsBtn');
    if (toolsBtn) {
      var toolsLabel = tr('shell.tools', 'Tools');
      var tl = toolsBtn.querySelector('.side-nav-launcher-label'); if (tl) tl.textContent = toolsLabel;
      toolsBtn.setAttribute('aria-label', toolsLabel); toolsBtn.title = toolsLabel;
    }
    var setBtn = $('zsSettingsBtn');
    if (setBtn) {
      var setLabel = tr('shell.settings', 'Settings');
      var sl = setBtn.querySelector('.zs-side-label'); if (sl) sl.textContent = setLabel;
      setBtn.setAttribute('aria-label', setLabel); setBtn.title = setLabel;
    }
    var sideNew = $('sidebarNewChat');
    if (sideNew) {
      var snLabel = tr('shell.newChat', 'New chat');
      var sn = sideNew.querySelector('.history-new-label'); if (sn) sn.textContent = snLabel;
      sideNew.setAttribute('aria-label', snLabel);
    }
    qsa('#thread .zs-stick .zs-block-label').forEach(function (n) { n.textContent = tr('shell.makeItStick', 'Make it stick'); });
    qsa('#thread .zs-next .zs-block-label').forEach(function (n) { n.textContent = tr('shell.whatNext', 'What next?'); });
    var labels = {
      quick: tr('shell.quickCheck', 'Quick check'), flashcards: tr('shell.flashcards', 'Flashcards'),
      diagram: tr('shell.diagram', 'Diagram'), whiteboard: tr('shell.whiteboard', 'Whiteboard'),
      listen: tr('shell.listen', 'Listen'),
      notes: tr('shell.notes', 'Notes'), tools: tr('shell.allTools', 'All tools')
    };
    qsa('#thread .zs-action[data-zs-action]').forEach(function (b) {
      var a = b.getAttribute('data-zs-action');
      if (a === 'more') { b.textContent = b.getAttribute('aria-expanded') === 'true' ? tr('shell.less', 'Less') : tr('shell.more', 'More'); return; }
      if (labels[a]) b.textContent = (a === 'listen' && b.classList.contains('is-speaking')) ? tr('shell.stop', 'Stop') : labels[a];
    });
    qsa('#thread .zs-next-more').forEach(function (b) { b.textContent = tr('shell.newQuestions', 'New questions'); });
    var tileMap = {
      review: [tr('shell.toolReview', 'Review'), tr('shell.toolReviewSub', 'Cards that are due now')],
      notes: [tr('shell.toolNotes', 'Notes'), tr('shell.toolNotesSub', 'Turn a lesson or file into notes')],
      diagrams: [tr('shell.toolDiagrams', 'Diagrams'), tr('shell.toolDiagramsSub', 'Draw an idea')],
      practice: [tr('shell.toolPractice', 'Practice'), tr('shell.toolPracticeSub', 'Answer a few questions')],
      fileshare: [tr('shell.toolFileShare', 'File share'), tr('shell.toolFileShareSub', 'Send files with a 2-hour link')]
    };
    qsa('.zs-tool-tile').forEach(function (tile) {
      var info = tileMap[tile.getAttribute('data-zs-tool')];
      if (!info) return;
      var b = tile.querySelector('b'); var sm = tile.querySelector('small');
      if (b) b.textContent = info[0]; if (sm) sm.textContent = info[1];
    });
    var toolsHost = $('pageTools');
    if (toolsHost) {
      var tsub = toolsHost.querySelector('.tools-page-sub');
      if (tsub) tsub.textContent = tr('shell.toolsSub', 'Pick one thing to do. Chat is always one tap away.');
      var mt = $('zsToolsMoreBtn');
      if (mt) mt.textContent = toolsHost.classList.contains('zs-tools-open') ? tr('shell.fewerTools', 'Fewer tools') : tr('shell.moreTools', 'More tools');
      var extraTitle = toolsHost.querySelector('.zs-tools-extra .tools-section-title');
      if (extraTitle) extraTitle.textContent = tr('shell.moreWays', 'More ways to study');
    }
    if (document.body && document.body.dataset.page === 'settings') {
      var settingsHost = $('pageSettings');
      if (settingsHost) settingsHost.dataset.zsSetSig = '';
      try { enhanceSettingsPage(); } catch (e) {}
    }
    if (authGuestState) { try { renderGuestStrip(); } catch (e) {} }
    var input = $('input');
    if (input && input.getAttribute('data-zs-placeholder')) input.removeAttribute('data-zs-placeholder');
    updateMicIdlePlaceholder();
  }

  /* ── Read aloud: short sentence chunks + synchronized word highlight ── */

  function speechPlainText(raw) {
    return String(raw == null ? '' : raw).replace(/\s+/g, ' ').trim();
  }

  function speechUnitText(node) {
    if (!node) return '';
    try {
      if (node.classList && (node.classList.contains('zivo-math') || node.classList.contains('zivo-math-fallback'))) {
        return speechPlainText(node.getAttribute('data-plain') || node.getAttribute('aria-label') || node.textContent || '');
      }
    } catch (e) {}
    return speechPlainText(node.textContent || '');
  }

  function renderNormalRowText(tx, raw) {
    if (!tx) return;
    tx.textContent = '';
    var rendered = false;
    if (window.ZivoRich && ZivoRich.hasAny(raw)) {
      try { ZivoRich.renderInto(tx, raw, { autolink: true }); rendered = true; } catch (e) {}
    }
    if (!rendered) tx.textContent = String(raw == null ? '' : raw);
  }

  function renderReadingWords(tx, raw) {
    if (!tx) return [];
    tx.classList.add('zs-reading');
    tx.textContent = '';
    var units = [];
    if (window.ZivoRich && ZivoRich.hasAny(raw)) {
      try {
        var res = ZivoRich.renderInto(tx, raw, { reveal: true, autolink: true });
        if (res && Array.isArray(res.units)) units = res.units;
        if (!units.length) units = qsa('.reveal-word', tx);
        if (units.length) return units;
        try { ZivoRich.renderInto(tx, raw, { autolink: true }); } catch (e) {}
        return [];
      } catch (e) {
        try { ZivoRich.renderInto(tx, raw, { autolink: true }); } catch (e2) { tx.textContent = String(raw == null ? '' : raw); }
        return [];
      }
    }
    var frag = document.createDocumentFragment();
    String(raw == null ? '' : raw).split(/(\s+)/).forEach(function (part) {
      if (!part) return;
      if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); return; }
      var sp = document.createElement('span');
      sp.className = 'reveal-word';
      sp.textContent = part;
      frag.appendChild(sp);
      units.push(sp);
    });
    tx.appendChild(frag);
    return units;
  }

  function speechBlockOf(node) {
    if (!node || !node.closest) return null;
    try { return node.closest('p, li, h1, h2, h3, h4, h5, h6, blockquote, td, th, pre, .rt-p'); } catch (e) { return null; }
  }

  function speechChunksFromUnits(units) {
    var chunks = [], cur = [], curLen = 0, curBlock = null, totalChars = 0;
    function flush() {
      if (!cur.length) return;
      var outUnits = cur;
      var text = outUnits.map(function (it) { return it.text; }).join(' ').replace(/\s+/g, ' ').trim();
      cur = []; curLen = 0; curBlock = null;
      if (!text || totalChars >= 6000) return;
      chunks.push({ units: outUnits, text: text, fractions: null });
      totalChars += text.length + 1;
    }
    function sentenceEnd(t) { return /[.!?…。！？]["'”’)\]]*$/.test(t); }
    function clauseEnd(t) { return /[,;:，、；：]["'”’)\]]*$/.test(t); }
    for (var i = 0; i < units.length; i++) {
      if (totalChars >= 6000) break;
      var el = units[i];
      var text = speechUnitText(el);
      if (!text) continue;
      var block = speechBlockOf(el);
      if (cur.length && block && curBlock && block !== curBlock) flush();
      var first = chunks.length === 0;
      var hardMax = first ? 120 : 210;
      var softMin = first ? 46 : 140;
      var sentenceMin = first ? 24 : 42;
      if (cur.length && curLen + 1 + text.length > hardMax && curLen >= 24) flush();
      if (cur.length) curLen += 1;
      cur.push({ el: el, text: text });
      curLen += text.length;
      if (!curBlock && block) curBlock = block;
      if (sentenceEnd(text) && curLen >= sentenceMin) { flush(); continue; }
      if (clauseEnd(text) && curLen >= softMin) { flush(); continue; }
      if (curLen >= hardMax && cur.length > 1) flush();
    }
    flush();
    return chunks;
  }

  function speechFractions(units) {
    var weights = [], total = 0;
    for (var i = 0; i < units.length; i++) {
      var txt = String(units[i].text || '');
      var core = txt.replace(/[\s.,;:!?()[\]{}"'“”‘’\u2013\u2014\-]/g, '');
      var w = Math.max(1, core.length);
      var tail = txt.slice(-1);
      if (/[.!?…。！？]/.test(tail)) w += 4;
      else if (/[,;:，、；：]/.test(tail)) w += 2;
      weights.push(w);
      total += w;
    }
    var starts = [], acc = 0;
    for (var j = 0; j < weights.length; j++) {
      starts.push(total > 0 ? acc / total : 0);
      acc += weights[j];
    }
    return starts;
  }

  function speechTimingForUnits(timing, units) {
    if (!timing || typeof timing !== 'object' || timing.schema !== 'zivo.speech' || !Array.isArray(timing.words)) return null;
    if (!units.length || timing.words.length !== units.length) return null;
    var duration = Number(timing.duration) || 0;
    var starts = [], ends = [], prev = 0;
    for (var i = 0; i < units.length; i++) {
      var w = timing.words[i];
      if (!w || typeof w.text !== 'string' || w.text !== units[i].text) return null;
      var s = Number(w.start), e = Number(w.end);
      if (!isFinite(s) || !isFinite(e) || s < -0.005 || e < -0.005 || (duration > 0 && s > duration + 0.1)) return null;
      if (s + 0.004 < prev) return null;
      s = Math.max(0, Math.max(prev, s));
      starts.push(s);
      ends.push(Math.max(s, e));
      prev = s;
    }
    return { starts: starts, ends: ends, duration: duration };
  }

  function stopSpeechHighlight(run) {
    if (!run) return;
    if (run.raf) { cancelAnimationFrame(run.raf); run.raf = 0; }
    if (run.activeEl) {
      try { run.activeEl.classList.remove('zs-read-active'); } catch (e) {}
      run.activeEl = null;
    }
    run.activeIndex = -1;
  }

  function ensureSpeechWordVisible(node) {
    if (!node || !node.isConnected) return;
    try {
      var rect = node.getBoundingClientRect();
      var comp = qs('.composer');
      var compRect = comp ? comp.getBoundingClientRect() : null;
      var topLimit = 84;
      var bottomLimit = (compRect ? compRect.top : window.innerHeight - 110) - 28;
      if (rect.top < topLimit) window.scrollBy({ top: rect.top - topLimit - 18, behavior: motionBehavior() });
      else if (rect.bottom > bottomLimit) window.scrollBy({ top: rect.bottom - bottomLimit + 20, behavior: motionBehavior() });
    } catch (e) {
      try { node.scrollIntoView({ block: 'nearest' }); } catch (e2) {}
    }
  }

  function setActiveSpeechWord(run, node) {
    if (!run || !node) return;
    if (run.activeEl === node) return;
    if (run.activeEl) { try { run.activeEl.classList.remove('zs-read-active'); } catch (e) {} }
    run.activeEl = node;
    try { node.classList.add('zs-read-active'); } catch (e) {}
    ensureSpeechWordVisible(node);
  }

  function startSpeechChunkHighlight(run, chunk, data, audio) {
    stopSpeechHighlight(run);
    if (!run || !chunk || !chunk.units || !chunk.units.length) return;
    var timing = speechTimingForUnits(data && data.timing, chunk.units);
    run.activeIndex = 0;
    setActiveSpeechWord(run, chunk.units[0].el);
    var tick = function () {
      if (!run || run.done || run.seq !== speechRunSeq || run.audio !== audio) return;
      if (!audio.paused) {
        var t = Number(audio.currentTime) || 0;
        var dur = Number(audio.duration) || 0;
        var idx = 0;
        if (timing) {
          if (timing.duration > 0 && dur > 0 && Math.abs(dur - timing.duration) > Math.max(0.08, timing.duration * 0.03)) {
            t = t * (timing.duration / dur);
          }
          var starts = timing.starts;
          while (idx + 1 < starts.length && starts[idx + 1] <= t + 0.001) idx++;
        } else {
          var frac = chunk.fractions || speechFractions(chunk.units);
          var p = dur > 0 ? Math.max(0, Math.min(1, t / dur)) : 0;
          while (idx + 1 < frac.length && frac[idx + 1] <= p + 0.0005) idx++;
        }
        if (idx !== run.activeIndex) {
          run.activeIndex = idx;
          var unit = chunk.units[idx];
          if (unit) setActiveSpeechWord(run, unit.el);
        }
      }
      run.raf = requestAnimationFrame(tick);
    };
    run.raf = requestAnimationFrame(tick);
  }

  function startStreamHighlight(run) {
    stopSpeechHighlight(run);
    if (!run || !run.stream || !run.chunks.length) return;
    run.activeIndex = 0;
    run.activeChunkIndex = -1;
    run.streamStartedAt = performance.now();
    var tick = function () {
      if (!run || run.done || run.seq !== speechRunSeq || !run.streaming || !run.stream) return;
      var h = run.stream;
      var t = 0, dur = 0;
      try {
        t = Number(h.currentTime()) || 0;
        dur = Number(h.duration());
      } catch (e) {}
      if (!run.resolved && (t > 0.015 || h.ended())) settleSpeechStart(run, true);
      var target = -1;
      for (var i = 0; i < run.chunks.length; i++) {
        var info = null;
        try { info = h.partInfo(i); } catch (e) { info = null; }
        if (!info || info.start === null || info.start === undefined || !isFinite(info.start)) continue;
        target = i;
        if (!info.done || t < info.end - 0.001) break;
      }
      if (target < 0) target = run.activeChunkIndex >= 0 ? run.activeChunkIndex : 0;
      var chunk = run.chunks[target];
      if (!chunk) { run.raf = requestAnimationFrame(tick); return; }
      var p = 0;
      var pinfo = null;
      try { pinfo = h.partInfo(target); } catch (e) {}
      if (pinfo && pinfo.start !== null && pinfo.start !== undefined && isFinite(pinfo.start)) {
        var localT = Math.max(0, t - pinfo.start);
        var localDur = pinfo.done ? Math.max(0, pinfo.end - pinfo.start) : 0;
        if (localDur > 0) p = Math.max(0, Math.min(0.9999, localT / localDur));
        else if (chunk.units && chunk.units.length) {
          var elapsed = Math.max(0, performance.now() - (run.streamStartedAt || performance.now()));
          p = Math.min(0.9999, (elapsed / (chunk.units.length * 320)) % 1);
        }
      }
      var idx = 0;
      var audible = t > 0.001 || h.ended();
      if (chunk.units && chunk.units.length) {
        var frac = chunk.fractions || speechFractions(chunk.units);
        while (idx + 1 < frac.length && frac[idx + 1] <= p + 0.0005) idx++;
        var unit = chunk.units[idx];
        if (unit && audible && (run.activeChunkIndex !== target || run.activeIndex !== idx)) {
          setActiveSpeechWord(run, unit.el);
        }
      }
      run.activeChunkIndex = target;
      run.activeIndex = idx;
      run.raf = requestAnimationFrame(tick);
    };
    run.raf = requestAnimationFrame(tick);
  }

  function restoreReadingRow(run) {
    if (!run || !run.textEl) return;
    stopSpeechHighlight(run);
    try { run.textEl.classList.remove('zs-reading'); } catch (e) {}
    renderNormalRowText(run.textEl, run.rawText);
  }

  function settleSpeechStart(run, ok) {
    if (!run || run.resolved) return;
    run.resolved = true;
    var fn = run.resolve;
    run.resolve = null;
    if (fn) { try { fn(!!ok); } catch (e) {} }
  }

  function finishSpeechRun(run, natural) {
    if (!run || run.done) return;
    run.done = true;
    if (run.stream) {
      var streamHandle = run.stream;
      run.stream = null;
      run.streaming = false;
      if (!natural) { try { streamHandle.stop(); } catch (e) {} }
    }
    if (run.audio) {
      try {
        run.audio.onended = null;
        run.audio.onerror = null;
        run.audio.pause();
        run.audio.currentTime = 0;
      } catch (e) {}
      if (currentAudio === run.audio) currentAudio = null;
      run.audio = null;
    }
    restoreReadingRow(run);
    if (run.btn) {
      try {
        run.btn.classList.remove('is-speaking');
        if (run.btn.getAttribute && run.btn.getAttribute('data-zs-action') === 'listen') run.btn.textContent = tr('shell.listen', 'Listen');
      } catch (e) {}
    }
    if (run.stopBtn) { try { run.stopBtn.hidden = true; } catch (e) {} }
    if (speechRun === run) speechRun = null;
    if (run.seq === speechRunSeq) {
      var stop = $('zsStopSpeak');
      if (stop) stop.hidden = true;
    }
    settleSpeechStart(run, !!natural);
  }

  function stopSpeaking() {
    speechRunSeq++;
    var run = speechRun;
    speechRun = null;
    if (run) finishSpeechRun(run, false);
    if (currentAudio) {
      try { currentAudio.pause(); currentAudio.currentTime = 0; } catch (e) {}
      currentAudio = null;
    }
    if (currentAudioUrl) {
      try { URL.revokeObjectURL(currentAudioUrl); } catch (e) {}
      currentAudioUrl = null;
    }
    qsa('#thread .msg.ai .ai-text.zs-reading').forEach(function (tx) {
      stopReadingText(tx);
    });
    qsa('.zs-action.is-speaking').forEach(function (b) { b.classList.remove('is-speaking'); });
    qsa('.zs-action[data-zs-action="listen"]').forEach(function (b) { b.textContent = tr('shell.listen', 'Listen'); });
    var stop = $('zsStopSpeak');
    if (stop) stop.hidden = true;
  }

  function stopReadingText(tx) {
    if (!tx) return;
    tx.classList.remove('zs-reading');
    qsa('.zs-read-active', tx).forEach(function (n) { n.classList.remove('zs-read-active'); });
    var row = tx.closest ? tx.closest('.msg.ai') : null;
    renderNormalRowText(tx, row ? rowText(row) : String(tx.textContent || ''));
  }

  function ensureStopSpeak() {
    var btn = $('zsStopSpeak');
    if (btn) return btn;
    btn = el('button', {
      type: 'button', id: 'zsStopSpeak', class: 'zs-stop-speak', hidden: true,
      'aria-label': 'Stop speaking', onclick: stopSpeaking
    }, [
      el('span', { 'aria-hidden': 'true', text: '■' }),
      el('span', { text: 'Stop speaking' })
    ]);
    document.body.appendChild(btn);
    return btn;
  }

  function fetchSpeechChunk(run, idx) {
    if (!run || run.done || run.seq !== speechRunSeq || idx >= run.chunks.length) return Promise.resolve(null);
    if (run.prefetch[idx]) return run.prefetch[idx];
    var chunk = run.chunks[idx];
    var eta = window.ZivoEta;
    if (!eta || typeof eta.ttsAsync !== 'function') return Promise.resolve(null);
    var pr = Promise.resolve(eta.ttsAsync({ text: chunk.text, speed: 1 }, {})).then(function (res) {
      if (!res || !res.ok || !res.data) return null;
      var d = res.data;
      var url = '';
      if (d.audio_b64) url = 'data:audio/wav;base64,' + d.audio_b64;
      else if (d.audio_url) url = d.audio_url;
      if (!url) return null;
      return { data: d, url: url };
    }).catch(function () { return null; });
    run.prefetch[idx] = pr;
    return pr;
  }

  function handleSpeechChunkFailure(run, idx) {
    if (!run || run.done || run.seq !== speechRunSeq) return;
    if (run.audio) {
      try { run.audio.onended = null; run.audio.onerror = null; run.audio.pause(); } catch (e) {}
      if (currentAudio === run.audio) currentAudio = null;
      run.audio = null;
    }
    finishSpeechRun(run, false);
    if (run.manual) {
      toast(tr('shell.listenFail', 'Could not read that answer aloud. Try again.'));
    } else {
      toast(tr('shell.listenFailOff', 'Could not read that answer aloud. Read aloud is now off.'));
      if (speakReplies) {
        speakReplies = false;
        try { localStorage.setItem(SPEAK_KEY, '0'); } catch (e) {}
        updateSpeakButton();
      }
    }
  }

  function prefetchSpeechAhead(run, idx) {
    if (!run || run.done || run.seq !== speechRunSeq) return;
    // Keep two sentence chunks queued in the on-device voice worker so the next
    // one is already synthesized when this chunk finishes, even on slower phones.
    for (var k = idx + 1; k <= idx + 2; k++) {
      if (k < run.chunks.length) fetchSpeechChunk(run, k);
    }
  }

  function playSpeechChunk(run, idx) {
    if (!run || run.done || run.seq !== speechRunSeq) return;
    if (idx >= run.chunks.length) { finishSpeechRun(run, true); return; }
    var chunk = run.chunks[idx];
    // Request the current chunk first, then queue the next two behind it.
    var current = fetchSpeechChunk(run, idx);
    prefetchSpeechAhead(run, idx);
    current.then(function (res) {
      if (!run || run.done || run.seq !== speechRunSeq) return;
      if (!res || !res.url) { handleSpeechChunkFailure(run, idx); return; }
      var audio = new Audio(res.url);
      run.audio = audio;
      currentAudio = audio;
      audio.onended = function () {
        if (!run || run.done || run.seq !== speechRunSeq || run.audio !== audio) return;
        try { audio.onended = null; audio.onerror = null; } catch (e) {}
        if (run.audio === audio) run.audio = null;
        if (currentAudio === audio) currentAudio = null;
        stopSpeechHighlight(run);
        playSpeechChunk(run, idx + 1);
      };
      audio.onerror = function () {
        if (!run || run.done || run.seq !== speechRunSeq || run.audio !== audio) return;
        handleSpeechChunkFailure(run, idx);
      };
      startSpeechChunkHighlight(run, chunk, res.data, audio);
      var playing;
      try { playing = audio.play(); } catch (e) { playing = Promise.reject(e); }
      Promise.resolve(playing).then(function () {
        if (!run || run.done || run.seq !== speechRunSeq) return;
        settleSpeechStart(run, true);
      }).catch(function () {
        if (!run || run.done || run.seq !== speechRunSeq) return;
        handleSpeechChunkFailure(run, idx);
      });
    }).catch(function () {
      if (run && !run.done && run.seq === speechRunSeq) handleSpeechChunkFailure(run, idx);
    });
  }

  function speakText(text, opts) {
    opts = opts || {};
    var clean = String(text == null ? '' : text).trim();
    if (!clean) return Promise.resolve(false);
    stopSpeaking();
    var eta = window.ZivoEta;
    if (!eta || typeof eta.ttsAsync !== 'function') return Promise.resolve(false);
    try {
      if (window.ZivoClientTTS && ZivoClientTTS.available() && typeof ZivoClientTTS.warmup === 'function') {
        ZivoClientTTS.warmup().catch(function () {});
      }
    } catch (e) {}
    var target = opts.row || null;
    if (!target && opts.textEl && opts.textEl.closest) target = opts.textEl.closest('.msg.ai');
    if (!target) {
      var rows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)');
      var norm = speechPlainText(clean);
      for (var ri = rows.length - 1; ri >= 0; ri--) {
        if (speechPlainText(rowText(rows[ri])) === norm) { target = rows[ri]; break; }
      }
    }
    var tx = target ? target.querySelector('.ai-text') : null;
    var raw = target ? rowText(target) : '';
    if (!raw) raw = clean;
    var seq = speechRunSeq;
    var stopBtn = ensureStopSpeak();
    stopBtn.hidden = false;
    if (opts.trigger) {
      try {
        opts.trigger.classList.add('is-speaking');
        if (opts.trigger.getAttribute && opts.trigger.getAttribute('data-zs-action') === 'listen') opts.trigger.textContent = tr('shell.stop', 'Stop');
      } catch (e) {}
    }
    var run = {
      seq: seq, row: target, textEl: tx, rawText: raw, btn: opts.trigger || null, stopBtn: stopBtn,
      manual: !!opts.manual, chunks: [], prefetch: {}, activeEl: null, activeIndex: -1,
      raf: 0, audio: null, done: false, resolved: false, resolve: null
    };
    var promise = new Promise(function (resolve) { run.resolve = resolve; });
    speechRun = run;
    if (tx) {
      var units = renderReadingWords(tx, raw);
      run.chunks = speechChunksFromUnits(units);
    }
    if (!run.chunks.length) {
      run.chunks = [{ units: [], text: clean.slice(0, 6000), fractions: null }];
    }
    run.chunks.forEach(function (chunk) {
      if (chunk.units && chunk.units.length) chunk.fractions = speechFractions(chunk.units);
    });
    var useStream = false;
    try {
      useStream = !!(window.ZivoClientTTS && typeof ZivoClientTTS.available === 'function' && ZivoClientTTS.available()
        && typeof ZivoClientTTS.stream === 'function'
        && (typeof window.AudioContext !== 'undefined' || typeof window.webkitAudioContext !== 'undefined'));
    } catch (e) { useStream = false; }
    if (useStream) {
      var streamHandle = null;
      try {
        var streamOpts = {
          parts: run.chunks.map(function (chunk) { return chunk.text; }),
          speed: 1
        };
        try {
          if (typeof currentSpokenVoice === 'function') {
            var lang = (typeof currentVoiceLanguage === 'function') ? currentVoiceLanguage() : 'en';
            var chosen = currentSpokenVoice(lang);
            if (chosen) streamOpts.voice = chosen;
            if (lang) streamOpts.language = lang;
          }
        } catch (e) {}
        streamHandle = window.ZivoClientTTS.stream(streamOpts);
      } catch (e) { streamHandle = null; }
      if (streamHandle && !streamHandle.error) {
        run.stream = streamHandle;
        run.streaming = true;
        startStreamHighlight(run);
        streamHandle.done.then(function (ok) {
          if (!run || run.done || run.seq !== speechRunSeq) return;
          if (ok) { finishSpeechRun(run, true); return; }
          if (run.resolved) { handleSpeechChunkFailure(run, 0); return; }
          // Streaming could not start: fall back to the chunked audio path.
          run.stream = null;
          run.streaming = false;
          stopSpeechHighlight(run);
          playSpeechChunk(run, 0);
        }, function () {
          if (!run || run.done || run.seq !== speechRunSeq) return;
          if (run.resolved) { handleSpeechChunkFailure(run, 0); return; }
          run.stream = null;
          run.streaming = false;
          stopSpeechHighlight(run);
          playSpeechChunk(run, 0);
        });
        return promise;
      }
    }
    playSpeechChunk(run, 0);
    return promise;
  }

  function ensureMicLiveBar() {
    var bar = $('zsMicLive');
    if (bar) return bar;
    var comp = qs('.composer');
    var wrap = comp && comp.closest ? comp.closest('.composer-wrap') : null;
    if (!wrap || !comp) return null;
    bar = el('div', {
      id: 'zsMicLive', class: 'zs-mic-livebar', hidden: true, role: 'status', 'aria-live': 'polite'
    }, [
      el('span', { class: 'zs-mic-dot', 'aria-hidden': 'true' }),
      el('span', { class: 'zs-mic-live-label', text: tr('shell.listening', 'Listening... tap Stop when you are done') }),
      el('span', { class: 'zs-mic-live-time', text: '0:00', 'aria-hidden': 'true' })
    ]);
    wrap.insertBefore(bar, comp);
    return bar;
  }

  function updateMicLiveBar(show, label, timeText) {
    var bar = ensureMicLiveBar();
    if (!bar) return;
    bar.hidden = !show;
    if (!show) return;
    if (label) {
      var lab = bar.querySelector('.zs-mic-live-label');
      if (lab) lab.textContent = label;
    }
    if (typeof timeText === 'string') {
      var t = bar.querySelector('.zs-mic-live-time');
      if (t) t.textContent = timeText;
    }
  }

  function fmtMicElapsed(ms) {
    var total = Math.max(0, Math.round(Number(ms || 0) / 1000));
    var m = Math.floor(total / 60);
    var s = total % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function micVoiceLang() {
    try { if (typeof window.tinyVoiceLang === 'function') return window.tinyVoiceLang() || 'en'; } catch (e) {}
    return 'en';
  }

  function joinSpeechText(base, addition) {
    var b = String(base == null ? '' : base);
    var t = String(addition == null ? '' : addition).replace(/\s+/g, ' ').trim();
    if (!t) return b;
    if (!b.trim()) return t;
    return b.replace(/\s+$/, '') + ' ' + t;
  }

  function combinedLiveText(live) {
    var committed = String(live.lastCommitted || '').trim();
    var tentative = String(live.lastTentative || '').trim();
    return committed + (committed && tentative ? ' ' : '') + tentative;
  }

  function applyComposerText(value, moveCaret) {
    var input = $('input');
    if (!input) return;
    input.value = String(value == null ? '' : value);
    try { input.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    try { if (typeof window.autosize === 'function') window.autosize(); else fitComposerInput(); } catch (e) {}
    try { if (typeof window.updateSend === 'function') window.updateSend(); } catch (e) {}
    if (moveCaret) {
      try { input.focus({ preventScroll: true }); } catch (e) { try { input.focus(); } catch (err) {} }
      try { input.setSelectionRange(input.value.length, input.value.length); } catch (e) {}
    }
    syncComposerSlot();
  }

  function setMicListeningVisual(on) {
    var stopSvg = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><rect x="6.5" y="6.5" width="11" height="11" rx="2.2"/></svg>';
    var btn = $('zsMicBtn');
    if (btn) {
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      btn.setAttribute('aria-label', on ? 'Stop talking' : 'Talk to Zivo');
      btn.title = on ? 'Stop talking' : 'Talk to Zivo';
      var ico = btn.querySelector('.zs-mic-ico');
      if (ico) ico.innerHTML = on ? stopSvg : icon('mic');
    }
    var orb = $('heroOrbBtn');
    if (orb) {
      orb.classList.toggle('is-listening', !!on);
      orb.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    document.body.classList.toggle('zs-mic-live', !!on);
    var input = $('input');
    if (input) {
      input.readOnly = !!on;
      if (on) input.placeholder = tr('shell.listeningShort', 'Listening...');
    }
    var send = $('sendBtn');
    if (send) {
      if (on) {
        send.setAttribute('aria-label', 'Send now');
        send.title = 'Send now';
      } else {
        send.setAttribute('aria-label', 'Send message');
        send.removeAttribute('title');
      }
    }
    var comp = qs('.composer');
    if (comp) comp.classList.toggle('zs-is-listening', !!on);
  }

  function micDictatingActive() {
    return !!(micLive || (micRecorder && micRecorder.state !== 'inactive') || micTranscribing || micSendAfter);
  }

  function micSendComposerNow() {
    micSendAfter = false;
    var input = $('input');
    if (!input || !input.value.trim()) return;
    try {
      if (typeof window.submitFromInput === 'function') { window.submitFromInput(); return; }
    } catch (e) {}
    var btn = $('sendBtn');
    if (btn) { try { btn.click(); } catch (e) {} }
  }

  function finishMicAndSend() {
    if (!micDictatingActive()) return;
    if (micSendAfter) return;
    micSendAfter = true;
    if (micLive) {
      if (!micLive.stopped) stopLiveRecording();
      return;
    }
    if (micRecorder && micRecorder.state !== 'inactive') { stopBlobRecording(); return; }
    // Already transcribing (blob fallback): handleMicStop resolves and sends when ready.
  }

  function hookMicSend() {
    if (window.__zsMicSendHooked) return;
    window.__zsMicSendHooked = true;
    document.addEventListener('click', function (ev) {
      var target = ev.target && ev.target.closest ? ev.target.closest('#sendBtn') : null;
      if (!target || !micDictatingActive()) return;
      ev.preventDefault();
      if (ev.stopImmediatePropagation) ev.stopImmediatePropagation(); else ev.stopPropagation();
      finishMicAndSend();
    }, true);
    window.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter' || ev.shiftKey) return;
      var target = ev.target;
      if (!target || target.id !== 'input') return;
      if (!micDictatingActive()) return;
      ev.preventDefault();
      if (ev.stopImmediatePropagation) ev.stopImmediatePropagation(); else ev.stopPropagation();
      finishMicAndSend();
    }, true);
  }

  function toggleMicDictation() {
    if (micBusy) return;
    if (micLive) { stopLiveRecording(); return; }
    if (micRecorder && micRecorder.state !== 'inactive') { stopBlobRecording(); return; }
    startMicRecording();
  }

  function startMicRecording() {
    hideMicNotice();
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
      var insecure = !(window.isSecureContext !== false || location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1');
      showMicNotice(insecure
        ? tr('shell.micInsecure', 'I can only use the microphone on a secure page. Type your question or open Zivo with https.')
        : tr('shell.micUnsupported', 'This browser cannot record voice. Type your question instead.'));
      return;
    }
    var Z = window.ZivoTinyASR;
    var canLive = !!(Z && typeof Z.startLive === 'function');
    if (!canLive && typeof window.MediaRecorder !== 'function') {
      showMicNotice(tr('shell.micUnsupported', 'This browser cannot record voice. Type your question instead.'));
      return;
    }
    stopSpeaking();
    var input = $('input');
    if (input && !input.getAttribute('data-zs-placeholder')) input.setAttribute('data-zs-placeholder', input.placeholder || 'Ask anything…');
    micBusy = true;
    if (!micLive && !micRecorder) {
      var btnWait = $('zsMicBtn');
      if (btnWait) btnWait.setAttribute('aria-label', 'Waiting for microphone permission');
    }
    var baseText = input ? input.value : '';
    var lang = micVoiceLang();
    var ac = canLive ? createLiveAudioContext() : null;
    navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }).then(function (stream) {
      micStream = stream;
      micBusy = false;
      if (!canLive) { startBlobRecording(stream, baseText, lang); return; }
      startLiveRecording(stream, baseText, lang, ac);
    }).catch(function (err) {
      micBusy = false;
      try { if (ac && ac.close) ac.close(); } catch (e) {}
      var name = (err && err.name) || '';
      if (name === 'NotAllowedError' || name === 'SecurityError' || name === 'PermissionDeniedError') {
        showMicNotice(tr('shell.micDenied', 'I cannot hear you yet. Allow microphone access, then tap the mic again.'));
      } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
        showMicNotice(tr('shell.micNotFound', 'No microphone was found. Connect one, or type your question.'));
      } else {
        showMicNotice(tr('shell.micFailed', 'I could not start the microphone. Try again, or type your question.'));
      }
    });
  }

  function createLiveAudioContext() {
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      var ac;
      try { ac = new AC({ sampleRate: 16000 }); } catch (e) { ac = new AC(); }
      if (ac && ac.state === 'suspended') {
        try { var p = ac.resume(); if (p && p.catch) p.catch(function () {}); } catch (e) {}
      }
      return ac;
    } catch (e) { return null; }
  }

  function cleanupLiveAudio(live) {
    if (!live) return;
    try { if (live.proc) { live.proc.onaudioprocess = null; live.proc.disconnect(); } } catch (e) {}
    try { if (live.source) live.source.disconnect(); } catch (e) {}
    try { if (live.sink) live.sink.disconnect(); } catch (e) {}
    try { if (live.ctx && live.ctx.close) live.ctx.close(); } catch (e) {}
    live.proc = null; live.source = null; live.sink = null; live.ctx = null;
  }

  function resampleLivePcm(pcm, rate) {
    var Z = window.ZivoTinyASR;
    if (Z && typeof Z.resampleTo16k === 'function') {
      try { return Z.resampleTo16k(pcm, rate); } catch (e) {}
    }
    if (!rate || rate === 16000) return pcm;
    var ratio = rate / 16000;
    var outLen = Math.floor(pcm.length / ratio);
    if (outLen <= 0) return new Float32Array(0);
    var out = new Float32Array(outLen);
    if (ratio > 1) {
      for (var i = 0; i < outLen; i++) {
        var start = Math.floor(i * ratio);
        var end = Math.min(pcm.length, Math.max(start + 1, Math.floor((i + 1) * ratio)));
        var sum = 0;
        for (var j = start; j < end; j++) sum += pcm[j];
        out[i] = sum / Math.max(1, end - start);
      }
    } else {
      for (var k = 0; k < outLen; k++) {
        var pos = k * ratio;
        var i0 = Math.floor(pos);
        var frac = pos - i0;
        var a = pcm[i0];
        var b = i0 + 1 < pcm.length ? pcm[i0 + 1] : a;
        out[k] = a + (b - a) * frac;
      }
    }
    return out;
  }

  function pumpLiveBlocks(live) {
    if (!live || micLive !== live) return;
    var session = live.session;
    if (!session || session.closed || session._ended) return;
    if (!live.blocks.length) return;
    var blocks = live.blocks;
    live.blocks = [];
    var total = 0;
    for (var i = 0; i < blocks.length; i++) total += blocks[i].length;
    if (!total) return;
    var merged = new Float32Array(total);
    var offset = 0;
    for (var j = 0; j < blocks.length; j++) { merged.set(blocks[j], offset); offset += blocks[j].length; }
    var pcm = resampleLivePcm(merged, live.rate || 16000);
    if (!pcm || !pcm.length) return;
    try { session.push(pcm); } catch (e) { live.failed = true; }
  }

  function makeBackupBlob(live) {
    var chunks = (live && live.backupChunks) || [];
    if (!chunks.length) return null;
    try { return new Blob(chunks, { type: (live && live.backupMime) || 'audio/webm' }); } catch (e) { return null; }
  }

  function stopBackupRecorder(live) {
    return new Promise(function (resolve) {
      var rec = live && live.backupRec;
      if (!rec || rec.state === 'inactive') { resolve(makeBackupBlob(live)); return; }
      var done = false;
      function finish() { if (done) return; done = true; resolve(makeBackupBlob(live)); }
      try { rec.onstop = finish; rec.stop(); } catch (e) { finish(); }
      setTimeout(finish, 1500);
    });
  }

  function startLiveRecording(stream, baseText, lang, ac) {
    var live = {
      stream: stream, ctx: ac, source: null, proc: null, sink: null, blocks: [], rate: 16000,
      timer: 0, startedAt: Date.now(), baseText: baseText, lang: lang, session: null, startPromise: null,
      lastCommitted: '', lastTentative: '', stopped: false, failed: false, finalizing: false,
      backupRec: null, backupChunks: [], backupMime: 'audio/webm'
    };
    micLive = live;
    setMicListeningVisual(true);
    updateMicLiveBar(true, tr('shell.listening', 'Listening... tap Stop when you are done'), '0:00');
    try {
      if (stream && typeof window.MediaRecorder === 'function') {
        var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
        var mime = types.find(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t); }) || '';
        live.backupRec = mime ? new window.MediaRecorder(stream, { mimeType: mime }) : new window.MediaRecorder(stream);
        live.backupMime = live.backupRec.mimeType || mime || 'audio/webm';
        live.backupRec.ondataavailable = function (ev) { if (ev.data && ev.data.size) live.backupChunks.push(ev.data); };
        live.backupRec.start(250);
      }
    } catch (e) { live.backupRec = null; }
    try {
      if (ac && ac.createMediaStreamSource && stream) {
        live.rate = ac.sampleRate || 16000;
        live.source = ac.createMediaStreamSource(stream);
        if (ac.createScriptProcessor) {
          live.proc = ac.createScriptProcessor(4096, 1, 1);
          live.proc.onaudioprocess = function (ev) {
            if (micLive !== live || live.stopped || live.finalizing) return;
            var ch = ev.inputBuffer.getChannelData(0);
            live.blocks.push(new Float32Array(ch));
          };
          live.sink = ac.createGain();
          live.sink.gain.value = 0;
          live.source.connect(live.proc);
          live.proc.connect(live.sink);
          live.sink.connect(ac.destination);
        }
      }
    } catch (e) { cleanupLiveAudio(live); }
    var Z = window.ZivoTinyASR;
    try {
      live.startPromise = Z.startLive(lang, {
        onStatus: function (msg) {
          if (micLive !== live || live.stopped || live.finalizing) return;
          if (!live.lastCommitted && !live.lastTentative) {
            updateMicLiveBar(true, tr('shell.listening', 'Listening... tap Stop when you are done'), fmtMicElapsed(Date.now() - live.startedAt));
          }
        },
        onProgress: function (p) {
          if (micLive !== live || live.stopped || live.finalizing) return;
          if (live.lastCommitted || live.lastTentative) return;
          var msg = tr('shell.gettingMic', 'Getting the microphone ready...');
          if (p && p.total) msg += ' ' + Math.round(Math.max(0, Math.min(1, p.loaded / p.total)) * 100) + '%';
          updateMicLiveBar(true, msg, fmtMicElapsed(Date.now() - live.startedAt));
        },
        onUpdate: function (st) {
          if (micLive !== live || live.stopped || live.finalizing) return;
          live.lastCommitted = String((st && st.committed) || '');
          live.lastTentative = String((st && st.tentative) || '');
          applyComposerText(joinSpeechText(live.baseText, combinedLiveText(live)), false);
          updateMicLiveBar(true, tr('shell.listening', 'Listening... tap Stop when you are done'), fmtMicElapsed(Date.now() - live.startedAt));
        },
        onError: function () {
          live.failed = true;
          if (micLive === live && !live.stopped && !live.finalizing) {
            updateMicLiveBar(true, tr('shell.micPaused', 'Listening paused. Tap Stop when you are done.'), fmtMicElapsed(Date.now() - live.startedAt));
          }
        }
      });
    } catch (e) {
      live.failed = true;
      live.startPromise = Promise.reject(e);
    }
    Promise.resolve(live.startPromise).then(function (session) {
      if (micLive !== live || live.stopped || live.finalizing) return;
      live.session = session;
      pumpLiveBlocks(live);
    }).catch(function () {
      live.failed = true;
      if (micLive === live && !live.stopped && !live.finalizing) {
        updateMicLiveBar(true, tr('shell.voiceNotReady', 'Voice is not ready yet. Tap the mic again in a moment.'), fmtMicElapsed(Date.now() - live.startedAt));
      }
    });
    live.timer = setInterval(function () {
      if (micLive !== live || live.stopped || live.finalizing) return;
      pumpLiveBlocks(live);
      updateMicLiveBar(true, null, fmtMicElapsed(Date.now() - live.startedAt));
    }, 180);
  }

  function finalizeLiveMic(live, finalText) {
    cleanupLiveAudio(live);
    try { if (live.stream) live.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    if (micLive === live) micLive = null;
    if (micStream === live.stream) micStream = null;
    live.session = null;
    micBusy = false;
    micTranscribing = false;
    var shouldSend = micSendAfter;
    micSendAfter = false;
    var input = $('input');
    if (input) input.readOnly = false;
    setMicListeningVisual(false);
    updateMicLiveBar(false);
    var text = String(finalText || '').replace(/\s+/g, ' ').trim();
    if (text) {
      applyComposerText(joinSpeechText(live.baseText, text), !shouldSend && document.body.classList.contains('zs-keyboard-user'));
    } else {
      applyComposerText(live.baseText, false);
      if (!shouldSend) showMicNotice(tr('shell.didNotCatch', 'I did not catch that. Tap the mic and try again.'));
    }
    syncComposerSlot();
    updateMicIdlePlaceholder();
    var btn = $('zsMicBtn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.setAttribute('aria-label', 'Talk to Zivo'); btn.title = 'Talk to Zivo'; }
    if (shouldSend) {
      if (input && input.value.trim()) micSendComposerNow();
      else showMicNotice(tr('shell.didNotCatch', 'I did not catch that. Tap the mic and try again.'));
    }
  }

  function stopLiveRecording() {
    var live = micLive;
    if (!live || live.stopped) return;
    live.stopped = true;
    live.finalizing = true;
    micBusy = true;
    if (live.timer) { clearInterval(live.timer); live.timer = 0; }
    var btn = $('zsMicBtn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.setAttribute('aria-label', 'Writing down your words'); }
    document.body.classList.remove('zs-mic-live');
    var orb = $('heroOrbBtn'); if (orb) orb.classList.remove('is-listening');
    updateMicLiveBar(true, tr('shell.writingWords', 'Writing down your words...'), fmtMicElapsed(Date.now() - live.startedAt));
    var input = $('input'); if (input) input.placeholder = tr('shell.writingWords', 'Writing down your words...');
    var backupPromise = stopBackupRecorder(live);
    var sessionPromise;
    if (live.session) {
      sessionPromise = Promise.resolve(live.session);
    } else if (live.startPromise) {
      sessionPromise = Promise.resolve(live.startPromise).then(function (s) { live.session = s; return s; }).catch(function () { return null; });
    } else {
      sessionPromise = Promise.resolve(null);
    }
    sessionPromise.then(function (session) {
      if (session && !session.closed && !session._ended) {
        live.session = session;
        pumpLiveBlocks(live);
        return session.finish().then(function (res) {
          return String((res && res.text) || '').trim();
        }).catch(function () { return ''; });
      }
      return '';
    }).then(function (finalText) {
      var text = String(finalText || '').trim() || combinedLiveText(live);
      if (text) return text;
      return backupPromise.then(function (blob) {
        if (!blob || !blob.size) return '';
        var Z = window.ZivoTinyASR;
        if (!Z || typeof Z.transcribeBlob !== 'function') return '';
        updateMicLiveBar(true, 'Transcribing on this device…', '');
        return Z.transcribeBlob(blob, live.lang).then(function (r) {
          return String((r && r.text) || '').trim();
        }).catch(function () { return ''; });
      });
    }).then(function (finalText) {
      finalizeLiveMic(live, finalText);
    }).catch(function () {
      finalizeLiveMic(live, combinedLiveText(live));
    });
  }

  function startBlobRecording(stream, baseText, lang) {
    micBlobBaseText = baseText;
    micBlobLang = lang;
    micChunks = [];
    try {
      var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      var mime = types.find(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t); }) || '';
      micRecorder = mime ? new window.MediaRecorder(stream, { mimeType: mime }) : new window.MediaRecorder(stream);
      micRecorder.ondataavailable = function (ev) { if (ev.data && ev.data.size) micChunks.push(ev.data); };
      micRecorder.onstop = handleMicStop;
      micRecorder.start(250);
      setMicListeningVisual(true);
      updateMicLiveBar(true, tr('shell.listening', 'Listening... tap Stop when you are done'), '0:00');
    } catch (e) {
      finishMicCleanup();
      showMicNotice(tr('shell.micFailed', 'I could not start the microphone. Try again, or type your question.'));
    }
  }

  function stopBlobRecording() {
    if (!micRecorder || micRecorder.state === 'inactive') return;
    var btn = $('zsMicBtn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.setAttribute('aria-label', 'Writing down your words'); }
    document.body.classList.remove('zs-mic-live');
    var orb = $('heroOrbBtn'); if (orb) orb.classList.remove('is-listening');
    var input = $('input'); if (input) input.placeholder = tr('shell.writingWords', 'Writing down your words...');
    try { micRecorder.stop(); } catch (e) { finishMicCleanup(); }
  }

  function stopMicRecording() {
    if (micLive) { stopLiveRecording(); return; }
    if (micRecorder && micRecorder.state !== 'inactive') stopBlobRecording();
  }

  function finishMicCleanup() {
    micBusy = false;
    try { if (micStream) micStream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    micStream = null;
    micRecorder = null;
    setMicListeningVisual(false);
    updateMicLiveBar(false);
    updateMicIdlePlaceholder();
    var btn = $('zsMicBtn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.setAttribute('aria-label', 'Talk to Zivo'); btn.title = 'Talk to Zivo'; }
  }

  function handleMicStop() {
    var chunks = micChunks.slice();
    var type = (micRecorder && micRecorder.mimeType) || 'audio/webm';
    var base = micBlobBaseText;
    var lang = micBlobLang || micVoiceLang();
    finishMicCleanup();
    var blob = new Blob(chunks, { type: type });
    if (!blob.size) { micSendAfter = false; showMicNotice(tr('shell.didNotCatch', 'I did not catch that. Tap the mic and try again.')); return; }
    if (!window.ZivoTinyASR || typeof window.ZivoTinyASR.transcribeBlob !== 'function') {
      micSendAfter = false;
      showMicNotice(tr('shell.voiceNotReady', 'Voice is not ready yet. Tap the mic again in a moment.'));
      return;
    }
    micBusy = true;
    micTranscribing = true;
    var input = $('input');
    if (input) input.placeholder = 'Turning speech into text…';
    window.ZivoTinyASR.transcribeBlob(blob, lang).then(function (res) {
      micBusy = false;
      micTranscribing = false;
      updateMicIdlePlaceholder();
      var shouldSend = micSendAfter;
      micSendAfter = false;
      var text = String((res && res.text) || '').replace(/\s+/g, ' ').trim();
      if (!text) {
        if (shouldSend && input && input.value.trim()) { micSendComposerNow(); return; }
        showMicNotice(tr('shell.didNotCatch', 'I did not catch that. Tap the mic and try again.'));
        return;
      }
      applyComposerText(joinSpeechText(base, text), false);
      if (shouldSend) micSendComposerNow();
    }).catch(function () {
      micBusy = false;
      micTranscribing = false;
      micSendAfter = false;
      updateMicIdlePlaceholder();
      showMicNotice(tr('shell.micFailed', 'I could not hear that recording. Tap the mic and try again.'));
    });
  }

  /* ── Bottom rail: Make it stick + endless What next? ────────────────── */

  function rowText(row) {
    if (!row) return '';
    var stored = row._replyText;
    if (stored && String(stored).trim()) return String(stored).trim();
    var t = row.querySelector('.ai-text');
    return t ? String(t.textContent || '').trim() : '';
  }

  function questionBefore(row) {
    if (!row) return '';
    if (row.dataset && row.dataset.question) return row.dataset.question;
    var prev = row.previousElementSibling;
    while (prev) {
      if (prev.classList && prev.classList.contains('msg') && prev.classList.contains('user')) {
        var bubble = prev.querySelector('.bubble');
        var q = bubble ? String(bubble.textContent || '').replace(/^You:\s*/i, '').trim() : '';
        if (q) return q;
      }
      prev = prev.previousElementSibling;
    }
    return '';
  }

  function isSubstantive(text) {
    var s = String(text || '').replace(/\s+/g, ' ').trim();
    return s.length >= 120;
  }

  function rowContext(row) {
    return {
      row: row,
      messageId: row && row.dataset ? Number(row.dataset.messageId || 0) || null : null,
      sessionId: row && row.dataset && row.dataset.sessionId ? row.dataset.sessionId : (window.sessionId || ''),
      question: questionBefore(row),
      reply: rowText(row)
    };
  }

  function localNextQuestions(reply, exclude) {
    var banned = {};
    (exclude || []).forEach(function (q) { banned[normQuestion(q)] = true; });
    var templates = [
      'Give me a simple everyday example of this.',
      'What is the most common mistake here?',
      'Walk me through a quick worked example.',
      'How would you explain this to a beginner?',
      'What should I remember first for a test?',
      'How does this connect to related ideas?'
    ];
    var out = [];
    templates.forEach(function (t) {
      if (out.length >= 4) return;
      if (banned[normQuestion(t)]) return;
      banned[normQuestion(t)] = true;
      out.push(t);
    });
    return out;
  }

  function normQuestion(s) {
    return String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  }

  function cleanQuestions(list, exclude) {
    var seen = {};
    (exclude || []).forEach(function (q) { seen[normQuestion(q)] = true; });
    var out = [];
    (list || []).forEach(function (item) {
      var q = typeof item === 'string' ? item : (item && (item.text || item.question) || '');
      q = String(q || '').replace(/\s+/g, ' ').trim();
      if (!q) return;
      var k = normQuestion(q);
      if (!k || seen[k]) return;
      seen[k] = true;
      out.push(q);
    });
    return out;
  }

  function renderNextQuestions(row, questions, loading) {
    var box = row.querySelector('.zs-next-list');
    if (!box) return;
    box.textContent = '';
    if (loading) {
      box.appendChild(el('div', { class: 'zs-next-loading', text: 'Finding next questions…' }));
      return;
    }
    var list = cleanQuestions(questions || [], []);
    if (!list.length) list = localNextQuestions(rowText(row), []);
    list = list.slice(0, 2);
    row._zsDisplayedNext = list.slice();
    list.forEach(function (q) {
      box.appendChild(el('button', {
        type: 'button', class: 'zs-next-item', text: q,
        'aria-label': 'Ask next: ' + q,
        onclick: function () { askSuggestion(row, q); }
      }));
    });
  }

  function askSuggestion(row, question) {
    var input = $('input');
    var q = String(question || '').trim();
    if (!q || !input) return;
    try { closeSidebarOverlays(); } catch (e) {}
    cancelVoiceOnLeave();
    input.value = q;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    try { if (typeof window.autosize === 'function') window.autosize(); } catch (e) {}
    try { if (typeof window.updateSend === 'function') window.updateSend(); } catch (e) {}
    try {
      if (typeof window.submitFromInput === 'function') { window.submitFromInput(); return; }
    } catch (e) {}
    var send = $('sendBtn');
    if (send && !send.disabled) send.click();
  }

  function fetchNextQuestions(row, exclude, cb) {
    var ctx = rowContext(row);
    var key = ctx.messageId ? String(ctx.messageId) : '';
    var prior = (row._zsAllNext || []).concat(exclude || []);
    function fallback() {
      var out = [];
      var guard = 0;
      while (out.length < 3 && guard < 6) {
        var batch = cleanQuestions(localNextQuestions(ctx.reply, prior.concat(out)), prior.concat(out));
        if (!batch.length) break;
        batch.forEach(function (q) { if (out.length < 3) out.push(q); });
        guard += 1;
      }
      var extras = [
        'What is another way to think about this?',
        'What should I try explaining in my own words?',
        'What is a good next question to test my understanding?',
        'Can you show me a simple example?',
        'What should I learn next?',
        'What is a common mistake here?'
      ];
      for (var i = 0; i < extras.length; i++) {
        if (out.length >= 3) break;
        if (prior.concat(out).indexOf(extras[i]) >= 0) continue;
        out.push(extras[i]);
      }
      var n = 1;
      while (out.length < 3) out.push('What else should I know about this?');
      out = out.slice(0, 3);
      row._zsAllNext = (row._zsAllNext || []).concat(out);
      cb(out);
    }
    if (!ctx.messageId) { fallback(); return; }
    var payload = {
      session_id: ctx.sessionId || undefined,
      message_id: ctx.messageId,
      question: ctx.question,
      reply: ctx.reply,
      exclude: prior,
      count: 3
    };
    postJson('/api/study/next_questions', payload).then(function (res) {
      var qs = cleanQuestions((res && res.questions) || [], prior).slice(0, 3);
      if (qs.length < 3) {
        var fill = cleanQuestions(localNextQuestions(ctx.reply, prior.concat(qs)), prior.concat(qs));
        qs = qs.concat(fill).slice(0, 3);
      }
      if (!qs.length) { fallback(); return; }
      row._zsAllNext = (row._zsAllNext || []).concat(qs);
      if (key) nextCache[key] = qs;
      cb(qs);
    }).catch(function () { fallback(); });
  }

  function loadNextQuestions(row, forceMore) {
    var box = row.querySelector('.zs-next-list');
    if (!box) return;
    var existing = Array.isArray(row._zsDisplayedNext) ? row._zsDisplayedNext : [];
    var loading = true;
    renderNextQuestions(row, [], true);
    fetchNextQuestions(row, forceMore ? existing : [], function (qs) {
      renderNextQuestions(row, qs, false);
      var moreBtn = row.querySelector('.zs-next-more');
      if (moreBtn) moreBtn.disabled = false;
    });
  }

  function makeRail(row) {
    if (!row || row.dataset.zsRail === '1') return;
    if (row.classList.contains('is-working') || row.classList.contains('is-regenerating') || row.classList.contains('streaming-answer') || row.classList.contains('zs-partial-answer')) return;
    if (row.dataset && row.dataset.streaming === 'true') return;
    if (row.classList.contains('msg') && row.classList.contains('user')) return;
    var body = row.querySelector('.ai-body');
    if (!body) return;
    var reply = rowText(row);
    if (!isSubstantive(reply)) return;
    row.dataset.zsRail = '1';

    var wrap = el('div', { class: 'zs-bottom', 'data-zs-bottom': '1' });
    var stick = el('div', { class: 'zs-block zs-stick' }, [
      el('span', { class: 'zs-block-label', text: tr('shell.makeItStick', 'Make it stick') })
    ]);
    var rail = el('div', { class: 'zs-stick-row' });
    var actionLabels = {
      quick: tr('shell.quickCheck', 'Quick check'),
      flashcards: tr('shell.flashcards', 'Flashcards'),
      diagram: tr('shell.diagram', 'Diagram'),
      whiteboard: tr('shell.whiteboard', 'Whiteboard'),
      listen: tr('shell.listen', 'Listen')
    };
    var actions = ['quick', 'flashcards', 'diagram', 'whiteboard', 'listen'];
    actions.forEach(function (action) {
      var b = el('button', {
        type: 'button', class: 'zs-action', 'data-zs-action': action, text: actionLabels[action],
        onclick: function () { handleRailAction(row, action, b); }
      });
      rail.appendChild(b);
    });
    var moreMenu = el('span', { class: 'zs-stick-more-menu', hidden: 'hidden' });
    [['notes', tr('shell.notes', 'Notes')], ['tools', tr('shell.allTools', 'All tools')]].forEach(function (pair) {
      var mb = el('button', {
        type: 'button', class: 'zs-action', 'data-zs-action': pair[0], text: pair[1],
        onclick: function () {
          if (pair[0] === 'tools') openToolArea('tools');
          else handleRailAction(row, pair[0], mb);
        }
      });
      moreMenu.appendChild(mb);
    });
    var moreBtn = el('button', {
      type: 'button', class: 'zs-action zs-action-more', 'data-zs-action': 'more',
      'aria-expanded': 'false', text: tr('shell.more', 'More'),
      onclick: function () {
        var open = moreBtn.getAttribute('aria-expanded') === 'true';
        moreBtn.setAttribute('aria-expanded', open ? 'false' : 'true');
        moreMenu.hidden = open;
        moreBtn.textContent = open ? tr('shell.more', 'More') : tr('shell.less', 'Less');
      }
    });
    rail.appendChild(moreBtn);
    rail.appendChild(moreMenu);
    stick.appendChild(rail);
    wrap.appendChild(stick);

    var nxt = el('div', { class: 'zs-block zs-next' }, [
      el('span', { class: 'zs-block-label', text: tr('shell.whatNext', 'What next?') }),
      el('div', { class: 'zs-next-list' })
    ]);
    var moreQ = el('button', {
      type: 'button', class: 'zs-next-more', text: tr('shell.newQuestions', 'New questions'),
      onclick: function () {
        if (moreQ.disabled) return;
        moreQ.disabled = true;
        loadNextQuestions(row, true);
      }
    });
    nxt.appendChild(moreQ);
    wrap.appendChild(nxt);
    body.appendChild(wrap);

    var initial = Array.isArray(row._zsNextQuestions) ? row._zsNextQuestions : null;
    if (initial && initial.length) {
      row._zsAllNext = initial.slice();
      renderNextQuestions(row, initial, false);
    } else if (row.dataset.history === '1') {
      var rows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)');
      var isLatest = rows.length && rows[rows.length - 1] === row;
      if (isLatest) loadNextQuestions(row, false);
      else {
        // Old history rows without stored questions keep one clickable refresh.
        renderNextQuestions(row, [], false);
        var list = row.querySelector('.zs-next-list');
        if (list) list.appendChild(el('div', { class: 'zs-next-loading', text: 'Open More questions for fresh ideas.' }));
      }
    } else {
      loadNextQuestions(row, false);
    }
  }

  function openWhiteboardForRow(row) {
    var api = null;
    try { api = window.ZivoWhiteboard || null; } catch (e) { api = null; }
    var question = String(questionBefore(row) || '').trim();
    var subject = 'general';
    try { if (api && typeof api.detectSubject === 'function') subject = api.detectSubject(question) || 'general'; } catch (e) {}
    if (api && typeof api.open === 'function') {
      api.open({ subject: subject, question: question });
      return;
    }
    try {
      document.dispatchEvent(new CustomEvent('zl-whiteboard-open', { detail: { subject: subject, question: question }, cancelable: true, bubbles: true }));
    } catch (e) {}
  }

  function handleRailAction(row, action, btn) {
    if (action === 'quick') { openQuickCheck(row, btn); return; }
    if (action === 'flashcards') { openFlashcards(row, btn); return; }
    if (action === 'diagram') { openInlineDiagram(row, btn); return; }
    if (action === 'whiteboard') { openWhiteboardForRow(row); return; }
    if (action === 'notes') { openToolArea('notes'); return; }
    if (action === 'listen') {
      if (btn && btn.classList.contains('is-speaking')) { stopSpeaking(); return; }
      speakText(rowText(row), { manual: true, row: row, trigger: btn });
      return;
    }
    if (action === 'more') { openToolArea('tools'); return; }
  }

  function openToolArea(page) {
    if (activeOverlay) closeOverlay();
    try { closeSidebarOverlays(); } catch (e) {}
    goPage(page);
  }

  /* ── Inline diagram: tap Diagram to draw the explanation in the chat ── */

  function directChild(parent, selector) {
    var nodes = parent ? parent.children : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].matches && nodes[i].matches(selector)) return nodes[i];
    }
    return null;
  }

  function mountDiagramSvg(wrap, svgOrRaw, btn) {
    if (!wrap) return false;
    var fig = null;
    if (typeof svgOrRaw === 'string') {
      var clean = null;
      try { if (typeof window.sanitizeSvg === 'function') clean = window.sanitizeSvg(svgOrRaw); } catch (e) {}
      if (clean) fig = el('figure', { class: 'zs-diagram-card', 'data-zs-diagram': '1' }, [clean]);
    } else if (svgOrRaw && svgOrRaw.nodeType) {
      fig = el('figure', { class: 'zs-diagram-card', 'data-zs-diagram': '1' }, [svgOrRaw]);
    }
    if (!fig) {
      showDiagramError(wrap, 'The diagram came back unreadable. Try again.', btn);
      return false;
    }
    setDiagramBody(wrap, fig);
    wrap.dataset.zsDiagramState = 'ready';
    wrap.removeAttribute('aria-busy');
    if (btn) btn.classList.add('is-done');
    return true;
  }

  function setDiagramBody(wrap, node) {
    var body = wrap ? wrap.querySelector('.zs-diagram-body') : null;
    if (!body) return null;
    body.textContent = '';
    if (node) body.appendChild(node);
    return body;
  }

  function buildInlineDiagramPending() {
    var head = el('div', { class: 'zs-diagram-pending-head' }, [
      el('span', { class: 'zs-diagram-dot', 'aria-hidden': 'true' }),
      el('span', { text: 'Drawing a diagram for this answer…' })
    ]);
    var skel = el('div', { class: 'zs-diagram-skel', 'aria-hidden': 'true' }, [
      el('div', { class: 'zs-diagram-skel-row' }, [
        el('div', { class: 'zs-diagram-skel-box' }),
        el('div', { class: 'zs-diagram-skel-box' })
      ]),
      el('div', { class: 'zs-diagram-skel-line w60' }),
      el('div', { class: 'zs-diagram-skel-line w40' })
    ]);
    return el('div', { class: 'zs-diagram-pending', role: 'status' }, [head, skel]);
  }

  function showDiagramError(wrap, message, btn) {
    if (!wrap || !wrap.isConnected) return;
    var retry = el('button', {
      type: 'button', class: 'zs-diagram-retry', text: tr('shell.tryAgain', 'Try again'),
      onclick: function () {
        var row = wrap.closest ? wrap.closest('.msg.ai') : null;
        if (row) startInlineDiagramJob(row, wrap, btn);
      }
    });
    var box = el('div', { class: 'zs-diagram-error', role: 'status' }, [
      el('span', { class: 'zs-diagram-error-text', text: message || 'Could not draw a diagram right now.' }),
      retry
    ]);
    wrap.dataset.zsDiagramState = 'error';
    wrap.removeAttribute('aria-busy');
    if (btn) btn.classList.remove('is-done');
    setDiagramBody(wrap, box);
  }

  function scrollToDiagram(node) {
    if (!node) return;
    setTimeout(function () {
      if (!node.isConnected) return;
      try { node.scrollIntoView({ behavior: motionBehavior(), block: 'center' }); }
      catch (e) { try { node.scrollIntoView(); } catch (err) {} }
    }, 30);
  }

  function pollInlineDiagram(row, wrap, jid, token, btn) {
    var stopped = false;
    var timer = 0;
    var attempt = 0;
    function isStale() { return stopped || !wrap.isConnected || wrap.dataset.zsDiagramToken !== token; }
    function stop() {
      stopped = true;
      clearTimeout(timer);
      if (wrap._zsDiagramStop === stop) wrap._zsDiagramStop = null;
    }
    wrap._zsDiagramStop = stop;
    function tick() {
      if (isStale()) { stop(); return; }
      fetch('/api/diagram_job?id=' + encodeURIComponent(jid), { cache: 'no-store', credentials: 'same-origin' })
        .then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (d) {
            return { ok: r.ok, status: r.status, body: d };
          });
        })
        .then(function (res) {
          if (isStale()) { stop(); return; }
          var d = res.body || {};
          if (res.ok && d.ok) {
            if (d.status === 'ready' && d.diagram) { stop(); mountDiagramSvg(wrap, d.diagram, btn); return; }
            if (d.status === 'failed' || d.status === 'cancelled') {
              stop();
              if (d.diagram) mountDiagramSvg(wrap, d.diagram, btn);
              else showDiagramError(wrap, d.error || 'Could not draw a diagram for this answer.', btn);
              return;
            }
          } else if (res.status === 404) {
            stop();
            showDiagramError(wrap, 'The diagram expired before it finished. Try again.', btn);
            return;
          } else if (res.status >= 400 && res.status < 500) {
            stop();
            showDiagramError(wrap, d.error || 'Could not load the diagram. Try again.', btn);
            return;
          }
          attempt += 1;
          if (attempt > 240) { stop(); showDiagramError(wrap, 'The diagram is taking too long. Try again.', btn); return; }
          timer = setTimeout(tick, 1500);
        })
        .catch(function () {
          if (isStale()) { stop(); return; }
          attempt += 1;
          if (attempt > 80) { stop(); showDiagramError(wrap, 'Could not reach the diagram illustrator. Try again.', btn); return; }
          timer = setTimeout(tick, 1500);
        });
    }
    timer = setTimeout(tick, 900);
  }

  function startInlineDiagramJob(row, wrap, btn) {
    if (!row || !wrap || !wrap.isConnected) return;
    var ctx = rowContext(row);
    var question = String(ctx.question || '').trim();
    var explanation = String(ctx.reply || '').trim();
    if (!explanation) {
      showDiagramError(wrap, 'Ask a question in chat first so Zivo can draw a diagram.', btn);
      return;
    }
    if (!question) question = 'Explain this answer clearly with a diagram: ' + explanation.slice(0, 120);
    if (question.length > 4000) question = question.slice(0, 4000);
    if (explanation.length > 12000) explanation = explanation.slice(0, 12000);
    if (wrap._zsDiagramStop) { try { wrap._zsDiagramStop(); } catch (e) {} }
    var token = 'd' + Date.now() + Math.random().toString(36).slice(2, 7);
    wrap.dataset.zsDiagramToken = token;
    wrap.dataset.zsDiagramState = 'pending';
    wrap.setAttribute('aria-busy', 'true');
    setDiagramBody(wrap, buildInlineDiagramPending());
    if (btn) btn.classList.remove('is-done');
    postJson('/api/diagram_job', {
      question: question,
      explanation: explanation,
      session_id: ctx.sessionId || undefined
    }).then(function (res) {
      if (!wrap.isConnected || wrap.dataset.zsDiagramToken !== token) return;
      var jid = res && (res.id || res.job_id);
      if (!jid) throw new Error((res && res.error) || 'Could not start the diagram.');
      pollInlineDiagram(row, wrap, jid, token, btn);
    }).catch(function (err) {
      if (!wrap.isConnected || wrap.dataset.zsDiagramToken !== token) return;
      showDiagramError(wrap, (err && err.message) || 'Could not draw a diagram right now.', btn);
    });
  }

  function watchLegacyDiagram(row, wrap, slot, btn) {
    var host = row ? row.querySelector('.ai-body') : null;
    var done = false;
    var obs = null;
    function finish() {
      if (done) return;
      if (!wrap.isConnected) { done = true; if (obs) obs.disconnect(); return; }
      if (!slot.isConnected) {
        done = true;
        if (obs) obs.disconnect();
        startInlineDiagramJob(row, wrap, btn);
        return;
      }
      if (slot.getAttribute('aria-busy') === 'true') return;
      var card = slot.querySelector('.diagram-card');
      if (!card) {
        done = true;
        if (obs) obs.disconnect();
        if (slot.parentNode) slot.parentNode.removeChild(slot);
        startInlineDiagramJob(row, wrap, btn);
        return;
      }
      var svg = card.querySelector('svg');
      if (!svg) return;
      done = true;
      if (obs) obs.disconnect();
      mountDiagramSvg(wrap, svg, btn);
      if (slot.parentNode) slot.parentNode.removeChild(slot);
    }
    if (typeof MutationObserver === 'function' && host) {
      obs = new MutationObserver(finish);
      obs.observe(host, { childList: true, subtree: true, attributes: true, attributeFilter: ['aria-busy'] });
    }
    finish();
  }

  function openInlineDiagram(row, btn) {
    if (!row) return;
    var body = row.querySelector('.ai-body');
    if (!body) return;
    var own = directChild(body, '.zs-diagram-wrap');
    if (own) {
      if (own.dataset.zsDiagramState === 'error') startInlineDiagramJob(row, own, btn);
      scrollToDiagram(own);
      return;
    }
    var wrap = el('div', { class: 'zs-diagram-wrap', 'data-zs-diagram-wrap': '1' }, [
      el('span', { class: 'zs-block-label', text: 'Diagram' }),
      el('div', { class: 'zs-diagram-body' })
    ]);
    var anchor = directChild(body, '.reply-actions') || directChild(body, '.zs-bottom');
    if (anchor && anchor.parentNode === body) body.insertBefore(wrap, anchor);
    else body.appendChild(wrap);
    // Reuse a diagram the chat shell already drew (or is still drawing) for this turn.
    var legacySlot = directChild(body, '.diagram-slot');
    var legacyCard = directChild(body, '.diagram-card');
    if (legacySlot) {
      var slotCard = legacySlot.querySelector('.diagram-card');
      var slotSvg = slotCard ? slotCard.querySelector('svg') : null;
      var busy = legacySlot.getAttribute('aria-busy') === 'true';
      var pendingCard = !!legacySlot.querySelector('.diagram-card.diagram-pending');
      if (slotSvg && !busy && !pendingCard) {
        mountDiagramSvg(wrap, slotSvg, btn);
        if (legacySlot.parentNode) legacySlot.parentNode.removeChild(legacySlot);
        scrollToDiagram(wrap);
        return;
      }
      wrap.dataset.zsDiagramState = 'pending';
      wrap.setAttribute('aria-busy', 'true');
      setDiagramBody(wrap, buildInlineDiagramPending());
      watchLegacyDiagram(row, wrap, legacySlot, btn);
      scrollToDiagram(wrap);
      return;
    }
    if (legacyCard) {
      var cardSvg = legacyCard.querySelector('svg');
      if (cardSvg) {
        mountDiagramSvg(wrap, cardSvg, btn);
        if (legacyCard.parentNode) legacyCard.parentNode.removeChild(legacyCard);
        scrollToDiagram(wrap);
        return;
      }
    }
    startInlineDiagramJob(row, wrap, btn);
    scrollToDiagram(wrap);
  }

  function scanThreadForRails() {
    qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)').forEach(function (row) {
      if (!row.dataset.zsRail && !row.querySelector('.zs-bottom')) makeRail(row);
    });
    // Remove rails from rows that no longer need them (e.g. working placeholders).
    qsa('#thread .msg.ai.is-working .zs-bottom, #thread .msg.ai .zs-hidden-legacy').forEach(function (n) { n.remove(); });
    // Keep the "What next?" questions on the newest answer only.
    var ready = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)');
    var latest = ready.length ? ready[ready.length - 1] : null;
    ready.forEach(function (row) {
      if (row !== latest) {
        var nextBlock = row.querySelector('.zs-bottom .zs-next');
        if (nextBlock) nextBlock.remove();
      }
    });
  }

  function latestReadyReplyRow() {
    var rows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)').filter(function (r) { return isSubstantive(rowText(r)); });
    return rows.length ? rows[rows.length - 1] : null;
  }

  /* ── Focused study overlay: Quick check & Flashcards ────────────────── */

  var overlayReturnFocus = null;
  var overlaySeq = 0;
  var overlayTitleSeq = 0;
  var overlayInertEls = [];

  function prefersReducedMotion() {
    try { return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches); } catch (e) { return false; }
  }
  function motionBehavior() { return prefersReducedMotion() ? 'auto' : 'smooth'; }

  function setOverlayInert(on) {
    var ov = $('zsToolOverlay');
    if (on) {
      overlayInertEls = [];
      Array.prototype.forEach.call(document.body.children, function (child) {
        if (!child || child === ov) return;
        if (child.tagName && /^(SCRIPT|STYLE|LINK|TEMPLATE)$/.test(child.tagName)) return;
        overlayInertEls.push({ el: child, inert: !!child.inert });
        try { child.inert = true; } catch (e) {}
      });
    } else {
      overlayInertEls.forEach(function (item) {
        try { item.el.inert = item.inert; } catch (e) {}
      });
      overlayInertEls = [];
    }
  }

  function ensureOverlay() {
    var ov = $('zsToolOverlay');
    if (ov) return ov;
    ov = el('div', { id: 'zsToolOverlay', class: 'zs-overlay', hidden: true, role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Study tool' });
    ov.addEventListener('click', function (ev) { if (ev.target === ov) closeOverlay(); });
    document.body.appendChild(ov);
    return ov;
  }

  function ensureOverlayEscape() {
    if (overlayKeyHandler) return;
    overlayKeyHandler = function (ev) {
      if (!activeOverlay) return;
      if (ev.key === 'Escape') { ev.preventDefault(); closeOverlay(); return; }
      if (ev.key !== 'Tab') return;
      var ov = $('zsToolOverlay');
      if (!ov) return;
      var focusables = qsa('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])', ov).filter(function (n) {
        return n.offsetParent !== null;
      });
      if (!focusables.length) { ev.preventDefault(); var panel = ov.querySelector('.zs-panel'); if (panel) panel.focus(); return; }
      var first = focusables[0], last = focusables[focusables.length - 1];
      if (ev.shiftKey && (document.activeElement === first || document.activeElement === ov.querySelector('.zs-panel'))) {
        ev.preventDefault(); last.focus();
      } else if (!ev.shiftKey && document.activeElement === last) {
        ev.preventDefault(); first.focus();
      }
    };
    document.addEventListener('keydown', overlayKeyHandler, true);
  }

  function setOverlay(content) {
    var ov = ensureOverlay();
    if (!activeOverlay) {
      overlayReturnFocus = (document.activeElement && document.activeElement.focus) ? document.activeElement : null;
      setOverlayInert(true);
    }
    overlaySeq += 1;
    ov.textContent = '';
    ov.appendChild(content);
    ov.hidden = false;
    activeOverlay = content;
    var title = content.querySelector('.zs-panel-title');
    if (title) {
      if (!title.id) title.id = 'zsPanelTitle' + (++overlayTitleSeq);
      ov.setAttribute('aria-labelledby', title.id);
      ov.removeAttribute('aria-label');
    }
    ensureOverlayEscape();
    var panel = content.querySelector('.zs-panel');
    if (panel) { try { panel.focus({ preventScroll: true }); } catch (e) {} }
    else { var closeBtn = content.querySelector('.zs-close'); if (closeBtn) { try { closeBtn.focus({ preventScroll: true }); } catch (e) {} } }
  }

  function closeOverlay() {
    var ov = $('zsToolOverlay');
    if (ov) ov.hidden = true;
    activeOverlay = null;
    overlaySeq += 1;
    setOverlayInert(false);
    var back = overlayReturnFocus;
    overlayReturnFocus = null;
    if (back && back.isConnected && back.focus) {
      try { back.focus({ preventScroll: true }); } catch (e) {}
    }
  }

  function panelShell(kicker, title, sub, body) {
    var panel = el('div', { class: 'zs-panel', role: 'document', tabindex: '-1' });
    var head = el('div', { class: 'zs-panel-head' }, [
      el('div', {}, [
        kicker ? el('p', { class: 'zs-panel-kicker', text: kicker }) : null,
        el('h2', { class: 'zs-panel-title', text: title }),
        sub ? el('p', { class: 'zs-panel-sub', text: sub }) : null
      ]),
      el('button', { type: 'button', class: 'zs-close', text: tr('buttons.close', 'Close'), onclick: closeOverlay })
    ]);
    panel.appendChild(head);
    if (body) panel.appendChild(body);
    return panel;
  }

  function panelLoading(msg) {
    return panelShell('', 'Getting ready...', '', el('div', { class: 'zs-panel-loading', role: 'status', 'aria-live': 'polite', text: msg || 'Preparing...' }));
  }

  function openQuickCheck(row, btn) {
    if (!row) return;
    var ctx = rowContext(row);
    if (!ctx.reply) { showMicNotice('Ask a question in chat first.'); return; }
    stopSpeaking();
    setOverlay(panelLoading('Writing a quick check from this answer...'));
    var token = overlaySeq;
    postJson('/api/study/quick_check', {
      session_id: ctx.sessionId || undefined,
      message_id: ctx.messageId || undefined,
      question: ctx.question,
      reply: ctx.reply
    }).then(function (res) {
      if (token !== overlaySeq || !activeOverlay) return;
      if (!res || !res.check_id || !Array.isArray(res.options)) throw new Error('Could not create a quick check.');
      renderQuickCheck(row, btn, ctx, res);
    }).catch(function (err) {
      if (token !== overlaySeq || !activeOverlay) return;
      var body = el('div', {}, [el('p', { class: 'zs-panel-sub', text: 'Something got in the way. You can try again.' })]);
      var actions = el('div', { class: 'zs-panel-actions' });
      actions.appendChild(el('button', { type: 'button', class: 'zs-btn-primary', text: tr('shell.tryAgain', 'Try again'), onclick: function () { openQuickCheck(row, btn); } }));
      actions.appendChild(el('button', { type: 'button', class: 'zs-btn-quiet', text: 'Close', onclick: closeOverlay }));
      body.appendChild(actions);
      setOverlay(panelShell('', 'Could not start a check', '', body));
    });
  }

  function renderQuickCheck(row, btn, ctx, check) {
    var started = Date.now();
    var answered = false;
    var options = Array.isArray(check.options) ? check.options.slice(0, 4) : [];
    var body = el('div');
    body.appendChild(el('p', { class: 'zs-question', text: check.question || 'Quick check' }));
    var list = el('div', { class: 'zs-options' });
    var letters = ['A', 'B', 'C', 'D'];
    var feedback = el('div', { class: 'zs-feedback', hidden: true, role: 'status', 'aria-live': 'polite', tabindex: '-1' });
    var actions = el('div', { class: 'zs-panel-actions', hidden: true });
    var anotherBtn = el('button', { type: 'button', class: 'zs-btn-primary', text: tr('shell.anotherCheck', 'Another check'), onclick: function () { openQuickCheck(row, btn); } });
    actions.appendChild(anotherBtn);
    actions.appendChild(el('button', { type: 'button', class: 'zs-btn-quiet', text: tr('shell.done', 'Done'), onclick: closeOverlay }));

    function submitAnswer(idx) {
      answered = false;
      qsa('.zs-option', list).forEach(function (x) {
        x.disabled = true;
        x.classList.remove('is-correct', 'is-wrong', 'is-muted');
      });
      feedback.hidden = false;
      feedback.className = 'zs-feedback';
      feedback.textContent = tr('shell.checking', 'Checking...');
      postJson('/api/study/quick_check_answer', {
        session_id: ctx.sessionId || '',
        check_id: check.check_id,
        selected: idx,
        elapsed_ms: Math.max(0, Date.now() - started)
      }).then(function (res) {
        if (!activeOverlay || !feedback.isConnected) return;
        answered = true;
        var correct = res && res.correct === true;
        var correctIdx = Number(res && res.correct_answer);
        qsa('.zs-option', list).forEach(function (x, i) {
          if (i === correctIdx) x.classList.add('is-correct');
          else if (i === idx && !correct) x.classList.add('is-wrong');
          else if (i !== idx) x.classList.add('is-muted');
        });
        feedback.className = 'zs-feedback ' + (correct ? 'is-correct' : 'is-wrong');
        feedback.textContent = '';
        feedback.appendChild(el('strong', { text: correct ? 'Correct.' : 'Not quite.' }));
        feedback.appendChild(el('div', { text: (res && res.explanation) || '' }));
        actions.hidden = false;
        if (res && res.review_summary && typeof window.updateReviewBadgeFromSummary === 'function') {
          try { window.updateReviewBadgeFromSummary(res.review_summary); } catch (e) {}
        }
        if (btn) { btn.classList.add('is-done'); btn.textContent = correct ? 'Quick check ✓' : 'Quick check'; }
        try { feedback.focus({ preventScroll: true }); } catch (e) {}
      }).catch(function () {
        if (!activeOverlay || !feedback.isConnected) return;
        qsa('.zs-option', list).forEach(function (x) { x.disabled = false; });
        feedback.className = 'zs-feedback is-wrong';
        feedback.textContent = '';
        feedback.appendChild(el('strong', { text: tr('shell.checkFailed', 'Could not check that answer.') }));
        var retry = el('button', {
          type: 'button', class: 'zs-btn-quiet', text: tr('shell.tryAgain', 'Try again'),
          onclick: function () { submitAnswer(idx); }
        });
        feedback.appendChild(retry);
        try { retry.focus({ preventScroll: true }); } catch (e) {}
      });
    }

    options.forEach(function (opt, idx) {
      var b = el('button', { type: 'button', class: 'zs-option', 'data-index': idx }, [
        el('span', { class: 'zs-option-letter', text: letters[idx] || '?' }),
        el('span', { text: String(opt) })
      ]);
      b.addEventListener('click', function () {
        if (answered) return;
        submitAnswer(idx);
      });
      list.appendChild(b);
    });
    body.appendChild(list);
    body.appendChild(feedback);
    body.appendChild(actions);
    var panel = panelShell('', tr('shell.quickCheck', 'Quick check'), tr('shell.quickCheckSub', 'Pick one answer.'), body);
    setOverlay(panel);
  }

  function openFlashcards(row, btn) {
    if (!row) return;
    var ctx = rowContext(row);
    if (!ctx.reply) { showMicNotice('Ask a question in chat first.'); return; }
    stopSpeaking();
    setOverlay(panelLoading('Making a few flashcards from this answer...'));
    var token = overlaySeq;
    postJson('/api/study/flashcards', {
      session_id: ctx.sessionId || undefined,
      message_id: ctx.messageId || undefined,
      question: ctx.question,
      reply: ctx.reply,
      count: 4
    }).then(function (res) {
      if (token !== overlaySeq || !activeOverlay) return;
      var cards = Array.isArray(res && res.cards) ? res.cards.filter(function (c) { return c && c.front && c.back; }) : [];
      if (!cards.length) throw new Error('Could not create flashcards from this answer.');
      renderDeck(row, btn, ctx, res, cards);
    }).catch(function () {
      if (token !== overlaySeq || !activeOverlay) return;
      var body = el('div', {}, [el('p', { class: 'zs-panel-sub', text: 'Something got in the way. You can try again.' })]);
      var actions = el('div', { class: 'zs-panel-actions' });
      actions.appendChild(el('button', { type: 'button', class: 'zs-btn-primary', text: tr('shell.tryAgain', 'Try again'), onclick: function () { openFlashcards(row, btn); } }));
      actions.appendChild(el('button', { type: 'button', class: 'zs-btn-quiet', text: 'Close', onclick: closeOverlay }));
      body.appendChild(actions);
      setOverlay(panelShell('', tr('shell.flashCouldNot', 'Could not make flashcards'), '', body));
    });
  }

  function renderDeck(row, btn, ctx, deck, cards) {
    var idx = 0;
    var flipped = false;
    var busy = false;
    var remembered = 0;
    var body = el('div');
    function render(focusSel) {
      body.textContent = '';
      if (idx >= cards.length) {
        body.appendChild(el('p', { class: 'zs-question', text: tr('shell.flashDeckDone', 'Deck complete.') }));
        body.appendChild(el('p', { class: 'zs-panel-sub', text: tr('shell.flashProgress', '{known} of {total} marked as known. These cards will come back in Review.', { known: remembered, total: cards.length }) }));
        var done = el('button', { type: 'button', class: 'zs-btn-primary', text: tr('shell.done', 'Done'), onclick: closeOverlay });
        var acts = el('div', { class: 'zs-panel-actions' }, [done]);
        body.appendChild(acts);
        if (btn) { btn.classList.add('is-done'); btn.textContent = 'Flashcards ✓'; }
        setTimeout(function () { try { done.focus({ preventScroll: true }); } catch (e) {} }, 0);
        return;
      }
      var card = cards[idx];
      body.appendChild(el('p', { class: 'zs-deck-progress', text: tr('shell.cardProgress', 'Card {i} of {n}', { i: idx + 1, n: cards.length }) }));
      var fc = el('button', { type: 'button', class: 'zs-flashcard', 'aria-label': flipped ? 'Answer shown. Tap to show question.' : 'Tap to show answer' }, [
        el('span', { class: 'zs-fc-hint', text: flipped ? 'Answer' : 'Question' }),
        el('span', { class: 'zs-fc-text', text: flipped ? card.back : card.front }),
        el('span', { class: 'zs-fc-hint', text: flipped ? 'Tap to see the question again' : 'Tap to show the answer' })
      ]);
      fc.addEventListener('click', function () { flipped = !flipped; render('.zs-flashcard'); });
      body.appendChild(fc);
      if (flipped) {
        var gradeRow = el('div', { class: 'zs-grade-row' });
        gradeRow.appendChild(el('button', {
          type: 'button', class: 'zs-btn-quiet', text: tr('shell.again', 'Again'),
          onclick: function () { gradeCard('again'); }
        }));
        var gotIt = el('button', {
          type: 'button', class: 'zs-btn-primary', text: tr('shell.gotIt', 'Got it'),
          onclick: function () { gradeCard('good'); remembered += 1; }
        });
        gradeRow.appendChild(gotIt);
        body.appendChild(gradeRow);
      }
      if (focusSel) {
        setTimeout(function () {
          var f = body.querySelector(focusSel);
          if (f) { try { f.focus({ preventScroll: true }); } catch (e) {} }
        }, 0);
      }
    }
    function gradeCard(grade) {
      if (busy) return;
      busy = true;
      var card = cards[idx];
      var itemId = card && card.id ? Number(card.id) : null;
      var done = function () { busy = false; flipped = false; idx += 1; render('.zs-flashcard'); };
      if (!itemId) { done(); return; }
      postJson('/api/review/grade', { item_id: itemId, grade: grade, elapsed_ms: 1200 }).then(function (res) {
        if (res && res.summary && typeof window.updateReviewBadgeFromSummary === 'function') {
          try { window.updateReviewBadgeFromSummary(res.summary); } catch (e) {}
        }
        done();
      }).catch(function () { done(); });
    }
    render();
    var title = deck.title || 'Flashcards';
    var topic = String(deck.topic || '').trim();
    var sub = topic && title.toLowerCase().indexOf(topic.toLowerCase()) < 0
      ? topic
      : cards.length + ' cards from this answer. Tap a card to reveal the answer.';
    var panel = panelShell('', title, sub, body);
    setOverlay(panel);
  }

  function quickCheckFromLatest() {
    var row = latestReadyReplyRow();
    if (!row) { toast('Ask a question in chat first, then try Quick check.'); return; }
    if (!row.dataset.zsRail) makeRail(row);
    openQuickCheck(row, row.querySelector('[data-zs-action="quick"]'));
  }

  function flashcardsFromLatest() {
    var row = latestReadyReplyRow();
    if (!row) { toast('Ask a question in chat first, then try Flashcards.'); return; }
    if (!row.dataset.zsRail) makeRail(row);
    openFlashcards(row, row.querySelector('[data-zs-action="flashcards"]'));
  }

  /* ── Tools area + extras ─────────────────────────────────────────────── */

  function openReviewRoom() {
    if (activeOverlay) closeOverlay();
    try {
      if (typeof window.openReviewOverlay === 'function') { window.openReviewOverlay(); return; }
    } catch (e) {}
    var b = $('reviewOpenBtn');
    if (b) b.click();
  }

  function enhanceToolsArea() {
    var host = $('pageTools');
    if (!host) return;
    var title = host.querySelector('.tools-page-title');
    if (title && title.textContent !== 'Tools') title.textContent = 'Tools';
    var sub = host.querySelector('.tools-page-sub');
    if (sub) sub.textContent = tr('shell.toolsSub', 'Pick one thing to do. Chat is always one tap away.');
    if (host.dataset.zsExtras === '1') return;
    host.dataset.zsExtras = '1';
    var sections = host.querySelector('.tools-sections');
    var feature = el('section', { class: 'zs-tools-feature', 'aria-label': 'Main tools' });
    var toolArt = window.ZIVO_TOOL_ART || {};
    var tileArtFallback = {
      review: '/site/assets/tools/review.webp',
      notes: '/site/assets/tools/notes.svg',
      diagrams: '/site/assets/tools/diagrams.webp',
      practice: '/site/assets/tools/practice.webp',
      fileshare: '/site/assets/tools/fileshare.svg'
    };
    [
      ['review', tr('shell.toolReview', 'Review'), tr('shell.toolReviewSub', 'Cards that are due now'), '/review/'],
      ['notes', tr('shell.toolNotes', 'Notes'), tr('shell.toolNotesSub', 'Turn a lesson or file into notes'), '/notes/'],
      ['diagrams', tr('shell.toolDiagrams', 'Diagrams'), tr('shell.toolDiagramsSub', 'Draw an idea'), '/diagrams/'],
      ['practice', tr('shell.toolPractice', 'Practice'), tr('shell.toolPracticeSub', 'Answer a few questions'), '/practice/'],
      ['fileshare', tr('shell.toolFileShare', 'File share'), tr('shell.toolFileShareSub', 'Send files with a 2-hour link'), '/file-share/']
    ].forEach(function (item) {
      var artSrc = toolArt[item[0]] || tileArtFallback[item[0]];
      var b = el('button', {
        type: 'button', class: 'zs-tool-tile', 'data-zs-tool': item[0],
        onclick: function () {
          if (String(item[3] || '').charAt(0) === '/') window.location.href = item[3];
          else { closeSidebarOverlays(); goPage(item[3]); }
        }
      }, [
        el('span', { class: 'zs-tool-tile-art', 'aria-hidden': 'true' }, [
          el('img', { src: artSrc, alt: '', width: '560', height: '420', loading: 'lazy', decoding: 'async' })
        ]),
        el('span', { class: 'zs-tool-tile-copy' }, [
          el('b', { text: item[1] }),
          el('small', { text: item[2] })
        ])
      ]);
      feature.appendChild(b);
    });
    var moreBtn = el('button', {
      type: 'button', id: 'zsToolsMoreBtn', class: 'zs-tools-more-btn', 'aria-expanded': 'false',
      text: tr('shell.moreTools', 'More tools'),
      onclick: function () {
        var open = host.classList.toggle('zs-tools-open');
        moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        moreBtn.textContent = open ? tr('shell.fewerTools', 'Fewer tools') : tr('shell.moreTools', 'More tools');
      }
    });
    if (sections && sections.parentNode === host) host.insertBefore(feature, sections);
    else host.appendChild(feature);
    if (sections && sections.parentNode === host) host.insertBefore(moreBtn, sections);
    else host.appendChild(moreBtn);

    var extra = el('section', { class: 'zs-tools-extra' }, [
      el('h2', { class: 'tools-section-title', text: tr('shell.moreWays', 'More ways to study') })
    ]);
    var grid = el('div', { class: 'zs-tools-extra-grid' });
    [
      ['Saved excerpts', function () { var b = $('savedOpenBtn'); if (b) b.click(); }],
      ['Files & uploads', function () { var b = $('filesOpenBtn'); if (b) b.click(); }],
      ['Code Sense (5 min)', function () { try { if (window.ZivoAgiVerify && window.ZivoAgiVerify.open) window.ZivoAgiVerify.open('verify'); } catch (e) {} }],
      ['Proof history', function () { try { if (window.ZivoAgiVerify && window.ZivoAgiVerify.open) window.ZivoAgiVerify.open('proofs'); } catch (e) {} }],
      ['Speaking speed log', function () { var b = $('dictationBtn'); if (b) b.click(); }],
      ['All standalone tools', function () { window.location.href = '/tools/'; }]
    ].forEach(function (pair) {
      grid.appendChild(el('button', { type: 'button', class: 'zs-tools-extra-btn', text: pair[0], onclick: pair[1] }));
    });
    extra.appendChild(grid);
    if (sections) sections.insertBefore(extra, sections.firstChild);
    else host.appendChild(extra);
  }

  var SETTINGS_TITLE_KEYS = {
    'Appearance': 'shell.cardAppearance',
    'Language': 'shell.cardLanguage',
    'Voice': 'shell.cardVoice',
    'Account': 'shell.cardAccount',
    'About you & memory': 'shell.cardAbout',
    'Reading comfort': 'shell.cardReading',
    'How I learn': 'shell.cardLearn',
    'Thinking depth': 'shell.cardThinking',
    'Language model': 'shell.cardModel',
    'Quick actions': 'shell.cardQuick',
    'Automations': 'shell.cardAutomations',
    'Privacy': 'shell.cardPrivacy',
    'Your data & backups': 'shell.cardData'
  };

  function settingsTitleLabel(title) {
    var key = SETTINGS_TITLE_KEYS[title];
    return key ? tr(key, title) : title;
  }

  var SETTINGS_CORE_TITLES = ['Appearance', 'Voice', 'Language', 'About you & memory', 'Account'];
  var SETTINGS_GROUP_BY_TITLE = {
    'Appearance': 'Everyday',
    'Voice': 'Everyday',
    'Language': 'Everyday',
    'About you & memory': 'Everyday',
    'Account': 'Everyday',
    'Reading comfort': 'More settings',
    'How I learn': 'More settings',
    'Thinking depth': 'More settings',
    'Language model': 'More settings',
    'Quick actions': 'More settings',
    'Automations': 'More settings',
    'Privacy': 'More settings',
    'Your data & backups': 'More settings'
  };
  var SETTINGS_COLLAPSE = {
    'Reading comfort': true, 'How I learn': true, 'Thinking depth': true, 'Language model': true,
    'Quick actions': true, 'Automations': true, 'Privacy': true, 'Your data & backups': true
  };

  function settingsCardTitle(card) {
    if (card && card.dataset && card.dataset.zsTitle) return card.dataset.zsTitle;
    var t = card ? card.querySelector('.pg-card-title') : null;
    return t ? String(t.textContent || '').replace(/\s+/g, ' ').trim() : '';
  }

  function settingsCardAnchor(card, title) {
    if (card.id) return card.id;
    var slug = String(title || 'section').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'section';
    var id = 'zs-set-' + slug;
    var n = 1;
    while (document.getElementById(id) && document.getElementById(id) !== card) id = 'zs-set-' + slug + '-' + (n++);
    card.id = id;
    return id;
  }

  function activateSettingsNav(navEl, id) {
    if (!navEl) return;
    qsa('.zs-set-nav-btn', navEl).forEach(function (x) {
      var on = x.getAttribute('data-zs-card') === id;
      x.classList.toggle('is-active', on);
      if (on) x.setAttribute('aria-current', 'true'); else x.removeAttribute('aria-current');
    });
  }

  function ensureSettingsScrollSpy() {
    if (window.__zsSetSpy) return;
    window.__zsSetSpy = true;
    var ticking = false;
    window.addEventListener('scroll', function () {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(function () {
        ticking = false;
        if (!document.body || document.body.dataset.page !== 'settings') return;
        var navEl = qs('#pageSettings .zs-set-nav');
        if (!navEl) return;
        var cards = qsa('#pageSettings .set-grid > .pg-card').filter(function (c) {
          return c.offsetParent !== null;
        });
        var current = null;
        cards.forEach(function (c) {
          var top = c.getBoundingClientRect().top;
          if (top <= 140) current = c;
        });
        if (!current && cards.length) current = cards[0];
        if (current && current.id) activateSettingsNav(navEl, current.id);
      });
    }, { passive: true });
  }

  function buildSettingsNav(navEl, cards) {
    if (!navEl) return;
    navEl.textContent = '';
    var items = [];
    cards.forEach(function (card) {
      var title = settingsCardTitle(card);
      if (!title) return;
      settingsCardAnchor(card, title);
      if (card.classList.contains('zs-set-advanced') && card.offsetParent === null) return;
      items.push({ card: card, title: title, group: SETTINGS_GROUP_BY_TITLE[title] || 'More' });
    });
    var groups = [];
    items.forEach(function (it) {
      var last = groups.length ? groups[groups.length - 1] : null;
      if (!last || last.label !== it.group) { groups.push({ label: it.group, items: [it] }); }
      else last.items.push(it);
    });
    groups.forEach(function (group) {
      var box = el('div', { class: 'zs-set-nav-group' });
      box.appendChild(el('span', { class: 'zs-set-nav-label', text: group.label }));
      group.items.forEach(function (it) {
        var b = el('button', {
          type: 'button', class: 'zs-set-nav-btn', text: settingsTitleLabel(it.title), 'data-zs-card': it.card.id,
          onclick: function () {
            activateSettingsNav(navEl, it.card.id);
            var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            try { it.card.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' }); } catch (e) { try { it.card.scrollIntoView(); } catch (err) {} }
          }
        });
        box.appendChild(b);
      });
      navEl.appendChild(box);
    });
    var active = qsa('#pageSettings .set-grid > .pg-card').filter(function (c) { return c.offsetParent !== null; })[0];
    if (active && active.id) activateSettingsNav(navEl, active.id);
    ensureSettingsScrollSpy();
  }

  function enhanceSettingsLanguageCard(host) {
    var card = host.querySelector('#languageCard');
    if (!card) return;
    var voiceField = null;
    qsa('.weekly-field', card).forEach(function (field) {
      if (field.querySelector('#settingVoiceLanguage')) voiceField = field;
    });
    var actions = card.querySelector('.rhythm-actions');
    if (voiceField && actions && voiceField.nextElementSibling !== actions) {
      actions.parentNode.insertBefore(voiceField, actions);
    }
  }

  function syncSettingsSpeakRow() {
    var b = $('zsSetSpeakToggle');
    if (!b) return;
    b.setAttribute('aria-checked', speakReplies ? 'true' : 'false');
    b.removeAttribute('aria-pressed');
    b.setAttribute('aria-label', 'Read answers aloud');
    b.title = speakReplies ? 'Read answers aloud is on' : 'Read answers aloud is off';
    var row = b.closest ? b.closest('.zs-set-pref') : null;
    if (row) row.classList.toggle('is-on', !!speakReplies);
  }

  function enhanceSettingsVoiceCard(host) {
    var voiceCard = null;
    qsa('.pg-card', host).forEach(function (card) {
      if (!voiceCard && settingsCardTitle(card) === 'Voice') voiceCard = card;
    });
    if (!voiceCard) return;
    var sub = voiceCard.querySelector('.pg-card-sub');
    if (sub) sub.textContent = 'Tap the mic or orb to talk. Choose how answers sound when read aloud.';
    qsa('.set-voice-line', voiceCard).forEach(function (row) {
      row.hidden = true;
      row.classList.add('zs-hidden-legacy');
    });
    var legacyNow = $('setVoiceNow'); if (legacyNow) legacyNow.hidden = true;
    if (!voiceCard.querySelector('#zsSetVoicePrefs')) {
      var wrap = el('div', { id: 'zsSetVoicePrefs', class: 'zs-set-prefs' });
      var speakRow = el('div', { class: 'zs-set-pref' }, [
        el('span', { class: 'zs-set-pref-ico', 'aria-hidden': 'true', html: icon('speaker') }),
        el('div', { class: 'zs-set-pref-text' }, [
          el('b', { text: 'Read answers aloud' }),
          el('small', { text: 'Zivo reads new answers out loud. You can also switch this in the top bar.' })
        ]),
        el('button', {
          type: 'button', id: 'zsSetSpeakToggle', class: 'zs-switch', role: 'switch',
          'aria-checked': speakReplies ? 'true' : 'false',
          'aria-label': 'Read answers aloud',
          onclick: function () { toggleSpeakReplies(); syncSettingsSpeakRow(); }
        }, [
          el('span', { class: 'zs-switch-knob', 'aria-hidden': 'true' })
        ])
      ]);
      var micRow = el('div', { class: 'zs-set-pref' }, [
        el('span', { class: 'zs-set-pref-ico', 'aria-hidden': 'true', html: icon('mic') }),
        el('div', { class: 'zs-set-pref-text' }, [
          el('b', { text: 'Talking to Zivo' }),
          el('small', { text: 'Tap the mic or orb, speak, then tap Stop. Your voice stays on this device.' })
        ]),
        el('span', { class: 'zs-badge', text: 'Private' })
      ]);
      wrap.appendChild(speakRow);
      wrap.appendChild(micRow);
      var voiceRow = voiceCard.querySelector('#setVoiceRow');
      if (voiceRow && voiceRow.parentNode === voiceCard) voiceCard.insertBefore(wrap, voiceRow);
      else voiceCard.appendChild(wrap);
      var speedHead = voiceCard.querySelector('.set-subhead');
      if (speedHead && /^Speed$/i.test(speedHead.textContent.trim())) speedHead.textContent = 'Speaking speed';
    }
    syncSettingsSpeakRow();
  }

  function enhanceSettingsPage() {
    if (!document.body || document.body.dataset.page !== 'settings') return;
    var host = $('pageSettings');
    if (!host) return;
    var grid = host.querySelector('.set-grid');
    if (!grid) return;
    var layout = host.querySelector('.zs-set-layout');
    if (!layout) {
      layout = el('div', { class: 'zs-set-layout' });
      var nav = el('aside', { class: 'zs-set-nav', 'aria-label': 'Settings sections' });
      var main = el('div', { class: 'zs-set-main' });
      grid.parentNode.insertBefore(layout, grid);
      layout.appendChild(nav);
      layout.appendChild(main);
      main.appendChild(grid);
    }
    var navEl = layout.querySelector('.zs-set-nav');
    var mainEl = layout.querySelector('.zs-set-main');
    var sub = host.querySelector('.page-head .page-sub');
    if (sub) sub.textContent = tr('shell.settingsSub', 'Choose how Zivo looks, talks and remembers you.');
    var cards = qsa('.pg-card', grid);
    cards.forEach(function (card) {
      var title = settingsCardTitle(card);
      if (title && !card.dataset.zsTitle) card.dataset.zsTitle = title;
      if (SETTINGS_COLLAPSE && SETTINGS_COLLAPSE[title]) card.classList.add('zs-set-advanced');
      else card.classList.remove('zs-set-advanced');
      if (title) {
        var heading = card.querySelector('.pg-card-title');
        if (heading) {
          var localized = settingsTitleLabel(title);
          if (heading.textContent !== localized) heading.textContent = localized;
        }
      }
    });
    var showAll = host.classList.contains('zs-set-show-all');
    if (!mainEl.querySelector('.zs-set-more-btn')) {
      var moreBtn = el('button', {
        type: 'button', class: 'zs-set-more-btn', 'aria-expanded': 'false', text: tr('shell.moreSettings', 'More settings'),
        onclick: function () {
          var open = host.classList.toggle('zs-set-show-all');
          moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
          moreBtn.textContent = open ? tr('shell.fewerSettings', 'Show fewer settings') : tr('shell.moreSettings', 'More settings');
          host.dataset.zsSetSig = '';
          enhanceSettingsPage();
        }
      });
      mainEl.appendChild(moreBtn);
    }
    var moreToggle = mainEl.querySelector('.zs-set-more-btn');
    if (moreToggle) {
      moreToggle.setAttribute('aria-expanded', showAll ? 'true' : 'false');
      moreToggle.textContent = showAll ? tr('shell.fewerSettings', 'Show fewer settings') : tr('shell.moreSettings', 'More settings');
    }
    var sig = (showAll ? 'all|' : 'core|') + cards.map(function (card) {
      var title = settingsCardTitle(card);
      if (title) settingsCardAnchor(card, title);
      return (card.id || '') + ':' + title;
    }).join('|');
    if (host.dataset.zsSetSig !== sig || !navEl.querySelector('.zs-set-nav-btn')) {
      host.dataset.zsSetSig = sig;
      buildSettingsNav(navEl, cards);
    }
    try { enhanceSettingsTextSize(cards); } catch (e) {}
    enhanceSettingsLanguageCard(host);
    enhanceSettingsVoiceCard(host);
  }

  function enhanceSettingsTextSize(cards) {
    var appCard = null;
    cards.forEach(function (c) {
      if (!appCard && settingsCardTitle(c) === 'Appearance') appCard = c;
    });
    if (!appCard || appCard.querySelector('.zs-textsize-row') || !window.ZivoReading) return;
    var current = 'md';
    try {
      var prefs = window.ZivoReading.getPrefs ? window.ZivoReading.getPrefs() : {};
      if (prefs && prefs.size) current = prefs.size;
    } catch (e) {}
    var tsLabel = tr('shell.textSize', 'Text size');
    var wrap = el('div', { class: 'zs-textsize' }, [
      el('span', { class: 'style-field-label', text: tsLabel })
    ]);
    var row = el('div', { class: 'zs-textsize-row', role: 'group', 'aria-label': tsLabel });
    [['sm', tr('shell.sizeSmall', 'Small')], ['md', tr('shell.sizeMedium', 'Medium')], ['lg', tr('shell.sizeLarge', 'Large')], ['xl', tr('shell.sizeXL', 'Extra large')]].forEach(function (pair) {
      var b = el('button', {
        type: 'button', class: 'zs-size-chip' + (pair[0] === current ? ' is-active' : ''),
        text: pair[1], 'data-zs-size': pair[0], 'aria-pressed': pair[0] === current ? 'true' : 'false'
      });
      b.addEventListener('click', function () {
        try { window.ZivoReading.setPref('size', pair[0]); } catch (e) {}
        qsa('.zs-size-chip', row).forEach(function (x) {
          var on = x === b;
          x.classList.toggle('is-active', on);
          x.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
      });
      row.appendChild(b);
    });
    wrap.appendChild(row);
    appCard.appendChild(wrap);
  }

  function scheduleSettingsEnhance() {
    if (zsSetEnhanceTimer) clearTimeout(zsSetEnhanceTimer);
    zsSetEnhanceTimer = setTimeout(function () {
      zsSetEnhanceTimer = 0;
      try { enhanceSettingsPage(); } catch (e) {}
    }, 40);
  }

  function watchSettingsPage() {
    var host = $('pageSettings');
    if (!host || zsSetObserver) return;
    try {
      zsSetObserver = new MutationObserver(function () {
        if (document.body && document.body.dataset.page === 'settings') scheduleSettingsEnhance();
      });
      zsSetObserver.observe(host, { childList: true, subtree: true });
    } catch (e) {}
  }

  function enhanceReviewRoom() {
    var sub = $('reviewSub');
    if (sub) sub.textContent = 'Quick checks and flashcards from your chats, one card at a time.';
    var mapTab = $('reviewTabMap');
    if (mapTab) mapTab.hidden = false;
    qsa('#reviewOverlay button').forEach(function (b) {
      if (/open learning map/i.test(String(b.textContent || '')) && !b.getAttribute('data-review-tab')) b.hidden = true;
    });
    var title = $('reviewTitle');
    if (title) title.textContent = 'Review';
    var tabs = qs('#reviewOverlay .review-tabs');
    if (tabs && !tabs.querySelector('.zs-key-hint')) {
      var hint = el('span', { class: 'zs-key-hint', 'aria-hidden': 'true' });
      hint.innerHTML = '<kbd>Space</kbd> flip <kbd>1-4</kbd> pick';
      tabs.appendChild(hint);
    }
  }

  /* ── Hooks, observers, init ──────────────────────────────────────────── */

  function observeThread() {
    var thread = $('thread');
    if (!thread || thread.dataset.zsObserved === '1') return;
    thread.dataset.zsObserved = '1';
    var scheduled = false;
    function schedule() {
      if (scheduled) return;
      scheduled = true;
      setTimeout(function () {
        scheduled = false;
        var aiRows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer):not(.zs-partial-answer)');
        var newest = aiRows.length ? aiRows[aiRows.length - 1] : null;
        scanThreadForRails();
        if (newest && newest.dataset.history !== '1' && newest.dataset.zsSpoken !== '1' && speakReplies) {
          newest.dataset.zsSpoken = '1';
          speakText(rowText(newest), { auto: true, row: newest });
        }
      }, 30);
    }
    try {
      var mo = new MutationObserver(function () { schedule(); });
      mo.observe(thread, { childList: true, subtree: true, characterData: true });
    } catch (e) {}
    schedule();
  }

  function hookSpeakOnNewReplies() {
    // The observer above handles live rows. Keep a light fallback for rows appended
    // by history/direct scripts while speak replies is on.
    if (window.__zsSpeakHooked) return;
    window.__zsSpeakHooked = true;
  }

  function fitComposerInput() {
    var input = $('input');
    if (!input) return;
    try {
      if (!input.value) { input.style.height = ''; return; }
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 150) + 'px';
    } catch (e) {}
  }

  var composerFitTimer = 0;
  function scheduleComposerFit() {
    if (composerFitTimer) clearTimeout(composerFitTimer);
    composerFitTimer = setTimeout(function () {
      composerFitTimer = 0;
      fitComposerInput();
    }, 50);
  }

  function buildMobileTabBar() {
    if ($('zsMobileTabBar')) { syncMobileTabBar(); return; }
    var items = [
      { id: 'tutor', label: 'Chat', svg: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>' },
      { id: 'review', label: 'Review', svg: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>' },
      { id: 'library', label: 'Library', svg: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>' },
      { id: 'tools', label: 'Tools', svg: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.8"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.8"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.8"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.8"/>' }
    ];
    var nav = el('nav', { id: 'zsMobileTabBar', 'aria-label': 'Workspace navigation' });
    items.forEach(function (it) {
      var b = el('button', {
        type: 'button', 'data-zs-tab': it.id,
        onclick: function () {
          if (it.id === 'review') { closeSidebarOverlays(); openReviewRoom(); return; }
          openToolArea(it.id);
        }
      });
      b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + it.svg + '</svg><span>' + it.label + '</span>';
      nav.appendChild(b);
    });
    document.body.appendChild(nav);
    syncMobileTabBar();
  }

  function syncMobileTabBar() {
    var nav = $('zsMobileTabBar');
    if (!nav) return;
    var page = (document.body && document.body.dataset && document.body.dataset.page) || 'tutor';
    var match = (page === 'tutor' || page === 'review' || page === 'library') ? page : 'tools';
    qsa('button[data-zs-tab]', nav).forEach(function (b) {
      var on = b.getAttribute('data-zs-tab') === match;
      b.classList.toggle('is-active', on);
      if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
    syncSlidingPills();
  }

  function syncKeyboardClass() {
    try {
      var vv = window.visualViewport;
      var open = !!(vv && (window.innerHeight - vv.height) > 150);
      document.body.classList.toggle('zs-kb-open', open);
    } catch (e) {}
  }
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', syncKeyboardClass);
  }
  window.addEventListener('resize', function () {
    syncKeyboardClass();
    requestAnimationFrame(syncSlidingPills);
  });
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(function () { requestAnimationFrame(syncSlidingPills); }).catch(function () {});
  }

  /* ── Calm acoustic chimes (optional subtle Web Audio feedback) ───────── */
  var zsAudioCtx = null;
  function chimeTone(freq, delay, dur, gainVal) {
    try {
      if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!zsAudioCtx) zsAudioCtx = new AC();
      if (zsAudioCtx.state === 'suspended') zsAudioCtx.resume().catch(function () {});
      var now = zsAudioCtx.currentTime + (delay || 0);
      var osc = zsAudioCtx.createOscillator();
      var g = zsAudioCtx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(freq, now);
      g.gain.setValueAtTime(0.0001, now);
      g.gain.exponentialRampToValueAtTime(gainVal || 0.035, now + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, now + dur);
      osc.connect(g);
      g.connect(zsAudioCtx.destination);
      osc.start(now);
      osc.stop(now + dur + 0.02);
    } catch (e) {}
  }
  window.ZivoChime = {
    correct: function () { chimeTone(523.25, 0, 0.16, 0.032); chimeTone(783.99, 0.065, 0.22, 0.028); },
    wrong: function () { chimeTone(261.63, 0, 0.15, 0.022); },
    complete: function () { chimeTone(523.25, 0, 0.18, 0.03); chimeTone(659.25, 0.08, 0.22, 0.028); chimeTone(783.99, 0.16, 0.30, 0.026); }
  };
  var zsChimeHooked = false;
  function hookChimes() {
    if (zsChimeHooked) return;
    zsChimeHooked = true;
    document.addEventListener('click', function (ev) {
      var opt = ev.target && ev.target.closest ? ev.target.closest('.quiz-option, .review-option') : null;
      if (!opt) return;
      setTimeout(function () {
        if (opt.classList.contains('correct') || opt.classList.contains('is-correct')) window.ZivoChime.correct();
        else if (opt.classList.contains('incorrect') || opt.classList.contains('is-wrong')) window.ZivoChime.wrong();
      }, 30);
    }, true);
  }

  /* ── Smooth sliding pill indicator for segmented controls ────────────── */
  function syncSlidingPills() {
    var hosts = qsa('.ns-tabs, .ab-tabs, .dg-tabs, #zsMobileTabBar');
    hosts.forEach(function (host) {
      if (!host.offsetWidth) return;
      var active = host.querySelector(':scope > .is-active');
      if (!active) return;
      host.classList.add('zs-slide-host', 'has-thumb');
      if (host.id === 'zsMobileTabBar') host.classList.add('is-dark-thumb');
      var thumb = host.querySelector(':scope > .zs-slide-thumb');
      if (!thumb) {
        thumb = el('span', { class: 'zs-slide-thumb', 'aria-hidden': 'true' });
        host.insertBefore(thumb, host.firstChild);
      }
      var hr = host.getBoundingClientRect();
      var ar = active.getBoundingClientRect();
      if (ar.width < 4 || ar.height < 4) return;
      thumb.style.width = Math.max(0, ar.width) + 'px';
      thumb.style.height = Math.max(0, ar.height) + 'px';
      thumb.style.transform = 'translate(' + (ar.left - hr.left) + 'px,' + (ar.top - hr.top) + 'px)';
    });
  }

  function quietRefreshButtons() {
    qsa('.app-page .page-actions button').forEach(function (b) {
      if (String(b.textContent || '').trim().toLowerCase() === 'refresh') {
        b.classList.add('zs-quiet-refresh');
      }
    });
  }

  /* ── First-screen cleanup for the deeper study pages ─────────────────── */

  function zsDetails(id, summaryText) {
    var d = document.createElement('details');
    d.className = 'zs-more-tools';
    if (id) d.id = id;
    var s = document.createElement('summary');
    s.textContent = summaryText;
    d.appendChild(s);
    return d;
  }

  function enhanceProgressPage() {
    var host = $('pageProgress');
    if (!host) return;
    if (host.querySelector(':scope > #zsProgressMore')) return;
    if (!host.querySelector('.pg-stats') && !host.querySelector('.pg-empty')) return;
    var moved = [];
    Array.prototype.forEach.call(host.children, function (ch) {
      if (ch.matches && ch.matches('.page-head, .pg-stats, #progressExtrasRow, .zs-more-tools, .pg-empty, .pg-error')) return;
      moved.push(ch);
    });
    if (!moved.length) return;
    var d = zsDetails('zsProgressMore', 'More about my progress');
    moved.forEach(function (n) { d.appendChild(n); });
    host.appendChild(d);
  }

  function enhanceTodayPage() {
    var host = $('pageToday');
    if (!host) return;
    var stats = host.querySelector('.pg-stats');
    var mcqBtn = $('todayStartSessionBtn');
    var quick = null;
    qsa('.pg-card', host).forEach(function (card) {
      var title = card.querySelector('.pg-card-title');
      if (title && /^Quick starts$/i.test(String(title.textContent || '').trim())) quick = card;
    });
    if (!stats && !quick && (!mcqBtn || mcqBtn.hidden)) {
      // Already simplified for this render; still tidy an empty jobs card.
      var jobsCard = $('todayJobsCard');
      if (jobsCard && !jobsCard.querySelector('.job-row, .jobs-row, .job-item')) {
        var txt = String(jobsCard.textContent || '');
        if (!txt.trim() || /No (study )?jobs|Nothing (is )?running/i.test(txt)) jobsCard.hidden = true;
      }
      return;
    }
    if (!host.querySelector('.pg-card')) return;
    if (stats) stats.remove();
    if (mcqBtn) { mcqBtn.hidden = true; mcqBtn.style.display = 'none'; }
    if (quick) quick.remove();
    var jobsCard2 = $('todayJobsCard');
    if (jobsCard2 && !jobsCard2.querySelector('.job-row, .jobs-row, .job-item')) {
      var txt2 = String(jobsCard2.textContent || '');
      if (!txt2.trim() || /No (study )?jobs|Nothing (is )?running/i.test(txt2)) jobsCard2.hidden = true;
    }
  }

  function enhanceVocabularyPage() {
    var host = $('pageVocabulary');
    if (!host) return;
    if (!host.querySelector('.pg-stats') && !host.querySelector('#vpTranslit')) return;
    var stats = host.querySelector('.pg-stats'); if (stats) stats.remove();
    qsa('.pg-card', host).forEach(function (card) {
      if (/Make words stick/i.test(String(card.textContent || ''))) card.remove();
    });
    var tbtn = $('vpTranslit'); if (tbtn) tbtn.hidden = true;
  }

  function enhanceJobsPage() {
    var host = $('pageJobs');
    if (!host) return;
    var head = host.querySelector('.page-head');
    if (!head) return;
    var sub = head.querySelector('.page-sub');
    if (sub) sub.textContent = 'Background work you started, like notes, diagrams and audiobooks.';
  }

  function enhanceSimplePages() {
    if (!document.body) return;
    var page = document.body.dataset.page || '';
    if (page === 'progress') enhanceProgressPage();
    else if (page === 'today') enhanceTodayPage();
    else if (page === 'vocabulary') enhanceVocabularyPage();
    else if (page === 'jobs') enhanceJobsPage();
  }

  function watchWorkspacePages() {
    var host = $('workspacePages');
    if (!host || host.dataset.zsPagesWatched === '1') return;
    host.dataset.zsPagesWatched = '1';
    var timer = 0;
    try {
      new MutationObserver(function () {
        if (timer) return;
        timer = setTimeout(function () {
          timer = 0;
          try { enhanceSimplePages(); updateComposerHeight(); } catch (e) {}
        }, 80);
      }).observe(host, { childList: true, subtree: true });
    } catch (e) {}
  }

  /* ── Guest strip and voice teardown ─────────────────────────────────── */

  var guestLimitNotice = '';
  var guestBlockedActive = false;

  function guestSignInHref() {
    try { if (typeof window.signInAuthUrl === 'function') return window.signInAuthUrl(); } catch (e) {}
    return '/login';
  }

  function renderGuestStrip(notice) {
    var wrap = qs('.composer-wrap');
    if (!wrap) return;
    var host = $('zsGuestStrip');
    if (!host) {
      host = el('div', { id: 'zsGuestStrip', class: 'zs-guest-strip', hidden: true, role: 'status', 'aria-live': 'polite' });
      var comp = wrap.querySelector('.composer');
      if (comp) wrap.insertBefore(host, comp);
      else wrap.appendChild(host);
    }
    host.textContent = '';
    if (!authGuestState || !authGuestState.auth_enabled || authGuestState.authenticated) {
      host.hidden = true;
      document.body.classList.remove('zs-guest-blocked');
      return;
    }
    var g = authGuestState.guest || {};
    var msg = notice || guestLimitNotice || '';
    var featureBlock = !!(msg && /feature/i.test(msg));
    var ended = !g.active && !featureBlock;
    if (ended) {
      host.className = 'zs-guest-strip is-ended';
      host.hidden = false;
      host.appendChild(el('div', { class: 'zs-guest-copy' }, [
        el('b', { text: tr('shell.guestEndedTitle', 'You have used your free guest preview.') }),
        el('span', { text: tr('shell.guestEndedText', 'Sign in to keep learning and save your chats.') })
      ]));
      host.appendChild(el('a', {
        class: 'zs-guest-cta', href: guestSignInHref(), text: tr('shell.signInContinue', 'Sign in to continue'),
        onclick: function () { try { if (typeof window.openAuthDialog === 'function') { /* noop */ } } catch (e) {} }
      }));
      document.body.classList.add('zs-guest-blocked');
      return;
    }
    document.body.classList.remove('zs-guest-blocked');
    if (featureBlock) {
      host.className = 'zs-guest-strip is-notice';
      host.hidden = false;
      host.appendChild(el('div', { class: 'zs-guest-copy' }, [
        el('span', { text: tr('shell.guestFeature', 'Sign in to use this feature. You can still ask questions in chat.') })
      ]));
      host.appendChild(el('a', { class: 'zs-guest-link', href: guestSignInHref(), text: tr('shell.signIn', 'Sign in') }));
      return;
    }
    if (!g.active) { host.hidden = true; return; }
    var turns = g.chat_turns || {};
    var left = (turns.remaining !== null && turns.remaining !== undefined) ? Number(turns.remaining) : 6;
    var limit = turns.limit ? Number(turns.limit) : 6;
    var mins = Math.max(1, Math.ceil(Number(g.remaining_seconds || 0) / 60));
    var low = left <= 2;
    host.className = 'zs-guest-strip' + (low ? ' is-low' : '');
    host.hidden = false;
    var text = low
      ? (left === 1 ? tr('shell.oneQuestionLeft', '1 question left. Sign in to keep your chats.') : tr('shell.questionsLeft', '{n} questions left. Sign in to keep your chats.', { n: left }))
      : tr('shell.youAreGuest', 'You are trying Zivo as a guest. You can ask {n} questions. Sign in to save your chats.', { n: limit });
    host.appendChild(el('span', { class: 'zs-guest-copy', text: text }));
    host.appendChild(el('a', { class: 'zs-guest-link', href: guestSignInHref(), text: tr('shell.signIn', 'Sign in') }));
  }

  var authGuestState = null;

  function refreshGuestStrip() {
    return fetch('/api/auth/me', { cache: 'no-store', credentials: 'same-origin' })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) {
        if (!d || typeof d !== 'object') return;
        authGuestState = {
          auth_enabled: !!d.auth_enabled,
          authenticated: !!d.authenticated,
          guest: d.guest || null
        };
        renderGuestStrip();
      }).catch(function () {});
  }

  function installGuestBridge() {
    if (window.__zsGuestBridge) return;
    window.__zsGuestBridge = true;
    var origSidebar = window.renderSidebarAccount;
    if (typeof origSidebar === 'function') {
      window.renderSidebarAccount = function () {
        var r = origSidebar.apply(this, arguments);
        try { refreshGuestStrip(); } catch (e) {}
        return r;
      };
    }
    window.zivoOnGuestLimit = function (data) {
      var g = data && data.guest ? data.guest : null;
      if (g) {
        authGuestState = authGuestState || { auth_enabled: true, authenticated: false, guest: null };
        authGuestState.guest = g;
        authGuestState.authenticated = false;
        authGuestState.auth_enabled = true;
      }
      var msg = (data && data.error) ? String(data.error) : '';
      guestLimitNotice = msg;
      if (msg && !/feature/i.test(msg)) guestLimitNotice = '';
      renderGuestStrip(msg);
      var ov = $('guestLimitOverlay');
      if (ov) ov.hidden = true;
      document.body.classList.remove('guest-limit-open');
    };
  }

  function cancelVoiceOnLeave() {
    stopSpeaking();
    if (micLive || (micRecorder && micRecorder.state !== 'inactive')) {
      micSendAfter = false;
      stopMicRecording();
    }
  }

  function updateComposerHeight() {
    var wrap = qs('.composer-wrap');
    if (!wrap) return;
    var h = Math.round(wrap.getBoundingClientRect().height || 0);
    if (h > 0) document.documentElement.style.setProperty('--composer-wrap-h', h + 'px');
  }

  function installBaseEnhancements() {
    // "+" opens the file picker directly instead of a tool menu.
    if (!window.__zsDirectPlus) {
      window.__zsDirectPlus = true;
      document.addEventListener('click', function (ev) {
        var btn = ev.target && ev.target.closest ? ev.target.closest('[data-zivo-upload-btn]') : null;
        if (!btn || !btn.closest('.composer')) return;
        ev.preventDefault();
        ev.stopImmediatePropagation();
        try {
          if (window.ZivoUpload && typeof window.ZivoUpload.openFilePicker === 'function') {
            window.ZivoUpload.openFilePicker();
            return;
          }
        } catch (e) {}
        var fi = btn.closest('.composer').querySelector('.zivo-upload-input');
        if (fi) { try { fi.click(); } catch (e) {} }
      }, true);
    }
    if (!window.__zsKeyUserHooked) {
      window.__zsKeyUserHooked = true;
      window.addEventListener('keydown', function (ev) {
        if (ev.key === 'Tab') document.body.classList.add('zs-keyboard-user');
      }, true);
    }
    var wrap = qs('.composer-wrap');
    if (wrap && typeof ResizeObserver === 'function' && !wrap.dataset.zsSized) {
      wrap.dataset.zsSized = '1';
      try { new ResizeObserver(updateComposerHeight).observe(wrap); } catch (e) {}
    }
    updateComposerHeight();
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) cancelVoiceOnLeave();
    });
  }

  function installEmbedNavigation() {
    var EMBED_TOOLS = { writing: 1, speaking: 1, review: 1, practice: 1, vocabulary: 1, plan: 1, library: 1, sources: 1 };
    var embedPage = '';
    try { embedPage = String(new URLSearchParams(location.search || '').get('page') || '').trim().toLowerCase(); } catch (e) {}
    window.__zsToolEmbedNav = embedPage;
    function goTop(target) {
      try {
        if (window.top && window.top !== window) window.top.location.href = target;
        else window.location.href = target;
      } catch (e) {
        try { window.location.href = target; } catch (err) {}
      }
    }
    if (typeof window.navigatePage === 'function' && !window.__zsEmbedNavWrapped) {
      window.__zsEmbedNavWrapped = true;
      var origNav = window.navigatePage;
      window.navigatePage = function (page, opts) {
        page = String(page || 'tutor').toLowerCase();
        if (opts && opts.fromHistory) return origNav.apply(this, arguments);
        if (page !== embedPage) {
          var target = EMBED_TOOLS[page] ? ('/' + page + '/') : (page === 'tutor' ? '/' : '/?page=' + encodeURIComponent(page));
          goTop(target);
          return false;
        }
        return origNav.apply(this, arguments);
      };
    }
    if (typeof window.openHistorySession === 'function' && !window.__zsEmbedHistoryWrapped) {
      window.__zsEmbedHistoryWrapped = true;
      window.openHistorySession = function (id) {
        if (!id) return Promise.resolve();
        goTop('/#chat=' + encodeURIComponent(String(id)));
        return new Promise(function () {});
      };
    }
    if (typeof window.practiseLibraryItem === 'function' && !window.__zsEmbedQuizWrapped) {
      window.__zsEmbedQuizWrapped = true;
      window.practiseLibraryItem = function (it) {
        if (!it || !it.session_id) return;
        try {
          sessionStorage.setItem('zivo-embed-chat-quiz', JSON.stringify({
            id: String(it.session_id), title: String(it.title || 'that idea').slice(0, 90)
          }));
        } catch (e) {}
        goTop('/#chat=' + encodeURIComponent(String(it.session_id)));
      };
    }
    if (typeof window.attachDocToComposer === 'function' && !window.__zsEmbedAttachWrapped) {
      window.__zsEmbedAttachWrapped = true;
      window.attachDocToComposer = function (doc) {
        if (!doc || !doc.id) return;
        try {
          sessionStorage.setItem('zivo-embed-attach-doc', JSON.stringify({
            id: String(doc.id), filename: doc.filename || 'Document', chars: Number(doc.chars) || 0
          }));
        } catch (e) {}
        goTop('/');
      };
    }
  }

  function init() {
    if (document.body && document.body.dataset.zsBuilt === '1') return;
    if (document.documentElement && document.documentElement.getAttribute('data-tool-embed') === '1') {
      if (document.body) { document.body.dataset.zsSimple = '1'; document.body.dataset.zsBuilt = '1'; }
      installEmbedNavigation();
      return;
    }
    if (document.body) {
      document.body.dataset.zsSimple = '1';
      document.body.dataset.zsBuilt = '1';
    }
    buildSidebar();
    buildTopbar();
    updateWelcomeCopy();
    hookHeroOrb();
    buildComposer();
    hookMicSend();
    enhanceToolsArea();
    enhanceReviewRoom();
    enhanceSettingsPage();
    watchSettingsPage();
    watchWorkspacePages();
    enhanceSimplePages();
    observeThread();
    hookSpeakOnNewReplies();
    installGuestBridge();
    installBaseEnhancements();
    syncFirstRunState();
    refreshGuestStrip();
    refreshShellCopy();
    window.addEventListener('zivo-i18n-ready', function () { try { refreshShellCopy(); } catch (e) {} });
    window.addEventListener('zivo-i18n-changed', function () { try { refreshShellCopy(); } catch (e) {} });
    ['hideWelcome', 'restoreWelcomeIfEmpty', 'newChat'].forEach(function (fnName) {
      var orig = window[fnName];
      if (typeof orig !== 'function' || orig.__zsWrapped) return;
      var wrapped = function () {
        var r = orig.apply(this, arguments);
        try { syncFirstRunState(); } catch (e) {}
        return r;
      };
      wrapped.__zsWrapped = true;
      window[fnName] = wrapped;
    });
    try {
      var welcomeEl = $('welcome');
      if (welcomeEl) new MutationObserver(function () { syncFirstRunState(); }).observe(welcomeEl, { attributes: true, attributeFilter: ['hidden'] });
      var threadEl = $('thread');
      if (threadEl) new MutationObserver(function () { syncFirstRunState(); updateComposerHeight(); }).observe(threadEl, { childList: true });
      var historyEl = $('historyList');
      if (historyEl) new MutationObserver(function () { syncFirstRunState(); }).observe(historyEl, { childList: true, subtree: true });
    } catch (e) {}
    scheduleComposerFit();
    scheduleSettingsEnhance();
    window.addEventListener('resize', scheduleComposerFit);
    window.addEventListener('orientationchange', scheduleComposerFit);
    window.addEventListener('resize', function () { setTimeout(updateComposerHeight, 60); });
    window.addEventListener('orientationchange', function () { setTimeout(updateComposerHeight, 120); });
    window.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && micDictatingActive()) {
        ev.preventDefault();
        ev.stopPropagation();
        micSendAfter = false;
        stopMicRecording();
        return;
      }
    }, true);
    document.addEventListener('zivo-nav-page', function () {
      cancelVoiceOnLeave();
      try { if (activeOverlay) closeOverlay(); } catch (e) {}
      setTimeout(function () {
        enhanceToolsArea(); enhanceReviewRoom(); enhanceSettingsPage(); hookHeroOrb(); syncMobileTabBar();
        quietRefreshButtons(); syncSlidingPills(); syncFirstRunState(); refreshGuestStrip(); syncComposerSlot();
        updateComposerHeight(); enhanceSimplePages();
      }, 30);
      setTimeout(function () { enhanceSimplePages(); updateComposerHeight(); }, 420);
    });
    document.addEventListener('click', function () {
      setTimeout(syncSlidingPills, 24);
    }, true);
    window.addEventListener('resize', function () { setTimeout(syncSlidingPills, 40); });
    // Enhance tools/review/settings when their page opens via navigatePage.
    var origNav = window.navigatePage;
    if (typeof origNav === 'function' && !window.__zsNavWrapped) {
      window.__zsNavWrapped = true;
      window.navigatePage = function (page, opts) {
        if (page === 'review' && document.body && document.body.dataset.zsSimple === '1') {
          cancelVoiceOnLeave();
          openReviewRoom();
          return undefined;
        }
        cancelVoiceOnLeave();
        var r = origNav.apply(this, arguments);
        setTimeout(function () { enhanceToolsArea(); enhanceReviewRoom(); enhanceSettingsPage(); hookHeroOrb(); syncMobileTabBar(); quietRefreshButtons(); syncSlidingPills(); syncFirstRunState(); updateComposerHeight(); enhanceSimplePages(); }, 20);
        setTimeout(function () { enhanceSettingsPage(); syncMobileTabBar(); quietRefreshButtons(); syncSlidingPills(); syncFirstRunState(); updateComposerHeight(); enhanceSimplePages(); }, 180);
        setTimeout(function () { enhanceSimplePages(); updateComposerHeight(); }, 450);
        return r;
      };
    }
    buildMobileTabBar();
    quietRefreshButtons();
    hookChimes();
    setTimeout(syncSlidingPills, 80);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  // Some feature scripts finish on DOMContentLoaded; run once more after load
  // without duplicating (guarded by body.dataset.zsSimple and element flags).
  window.addEventListener('load', function () {
    try {
      buildSidebar(); buildTopbar(); updateWelcomeCopy(); hookHeroOrb(); buildComposer(); hookMicSend();
      enhanceToolsArea(); enhanceReviewRoom(); enhanceSettingsPage(); watchSettingsPage(); scanThreadForRails();
      scheduleComposerFit(); scheduleSettingsEnhance(); buildMobileTabBar(); quietRefreshButtons();
      installBaseEnhancements(); syncFirstRunState(); refreshGuestStrip(); syncComposerSlot(); updateComposerHeight(); refreshShellCopy();
    } catch (e) {}
  });

  window.ZivoStudyChat = {
    quickCheckFromLatest: quickCheckFromLatest,
    flashcardsFromLatest: flashcardsFromLatest,
    openTool: openToolArea,
    openReview: openReviewRoom,
    speakText: function (text) { return speakText(text, { manual: true }); },
    stopSpeaking: stopSpeaking,
    isSpeakingEnabled: function () { return speakReplies; },
    refreshRails: scanThreadForRails,
    refreshGuest: refreshGuestStrip,
    state: function () {
      return {
        speakReplies: speakReplies,
        firstRun: !!(document.body && document.body.classList.contains('zs-first-run')),
        guestBlocked: !!(document.body && document.body.classList.contains('zs-guest-blocked')),
        sidebarBuilt: !!(document.body && document.body.dataset.zsSimple === '1'),
        overlayOpen: !!($('zsToolOverlay') && !$('zsToolOverlay').hidden),
        micLive: !!micLive,
        micBusy: !!micBusy,
        micTranscribing: !!micTranscribing,
        micSendAfter: !!micSendAfter
      };
    }
  };
})();
