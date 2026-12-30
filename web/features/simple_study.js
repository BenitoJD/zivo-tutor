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

  try { localStorage.setItem('zivo-starter-dismissed-v1', '1'); } catch (e) {}

  var SPEAK_KEY = 'zivo-speak-replies';
  var speakReplies = false;
  try { speakReplies = localStorage.getItem(SPEAK_KEY) === '1'; } catch (e) {}

  var nextCache = {};
  var currentAudio = null;
  var currentAudioUrl = null;
  var micRecorder = null;
  var micStream = null;
  var micChunks = [];
  var micBusy = false;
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

    if (reviewBtn) {
      var label = reviewBtn.querySelector('.review-open-label');
      if (label) label.textContent = 'Review';
      reviewBtn.classList.remove('zav-loop-btn', 'zav-loop-review');
      reviewBtn.classList.add('zs-side-row');
      if (!reviewBtn.querySelector('.zs-side-ico')) {
        var rIco = el('span', { class: 'zs-side-ico', 'aria-hidden': 'true', html: icon('review') });
        reviewBtn.insertBefore(rIco, reviewBtn.firstChild);
      }
      nav.appendChild(reviewBtn);
    }

    if (toolsBtn) {
      var tLabel = toolsBtn.querySelector('.side-nav-launcher-label');
      if (tLabel) tLabel.textContent = 'Tools';
      toolsBtn.classList.add('zs-side-row');
      toolsBtn.setAttribute('aria-label', 'Tools');
      toolsBtn.setAttribute('title', 'Tools');
      if (!toolsBtn.querySelector('.zs-side-ico')) {
        var tIco = el('span', { class: 'zs-side-ico', 'aria-hidden': 'true', html: icon('tools') });
        toolsBtn.insertBefore(tIco, toolsBtn.firstChild);
      }
      nav.appendChild(toolsBtn);
    }

    var settingsBtn = el('button', {
      type: 'button', class: 'zs-side-row', id: 'zsSettingsBtn',
      'aria-label': 'Settings', title: 'Settings',
      onclick: function () { closeSidebarOverlays(); goPage('settings'); }
    }, [
      el('span', { class: 'zs-side-ico', 'aria-hidden': 'true', html: icon('settings') }),
      el('span', { class: 'zs-side-label', text: 'Settings' })
    ]);
    nav.appendChild(settingsBtn);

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
    var btn = el('button', {
      type: 'button', id: 'zsSpeakBtn', class: 'zs-speak-btn',
      'aria-pressed': speakReplies ? 'true' : 'false',
      'aria-label': 'Speak replies',
      title: speakReplies ? 'Speak replies on. Click to turn off.' : 'Speak replies off. Click to turn on.',
      onclick: toggleSpeakReplies
    }, [
      el('span', { class: 'zs-speak-ico', 'aria-hidden': 'true', html: icon('speaker') }),
      el('span', { class: 'zs-speak-label', text: 'Speak replies' }),
      el('span', { class: 'zs-off-slash', 'aria-hidden': 'true', html: icon('slash') })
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
    toast(speakReplies ? 'Zivo will speak replies aloud.' : 'Replies are text only.');
  }

  function updateSpeakButton() {
    var btn = $('zsSpeakBtn');
    if (!btn) return;
    btn.setAttribute('aria-pressed', speakReplies ? 'true' : 'false');
    btn.title = speakReplies ? 'Speak replies on. Click to turn off.' : 'Speak replies off. Click to turn on.';
  }

  function updateWelcomeCopy() {
    var sub = qs('#welcome .welcome-sub');
    if (sub) sub.textContent = 'Ask anything. Zivo explains clearly, then helps you make it stick.';
  }

  function buildComposer() {
    var comp = qs('.composer');
    if (!comp || comp.dataset.zsBuilt === '1') return;
    comp.dataset.zsBuilt = '1';
    var sendBtn = $('sendBtn');
    var mic = el('button', {
      type: 'button', id: 'zsMicBtn', class: 'zs-mic', 'aria-label': 'Speak to type',
      'aria-pressed': 'false', title: 'Tap to speak and turn your words into text',
      onclick: toggleMicDictation
    }, [
      el('span', { 'aria-hidden': 'true', html: icon('mic') })
    ]);
    if (sendBtn && sendBtn.parentNode === comp) comp.insertBefore(mic, sendBtn);
    else comp.appendChild(mic);
    updateMicIdlePlaceholder();
  }

  function updateMicIdlePlaceholder() {
    var input = $('input');
    if (input && !micRecorder && !micBusy) input.placeholder = input.getAttribute('data-zs-placeholder') || 'Ask anything…';
  }

  function stopSpeaking() {
    if (currentAudio) {
      try { currentAudio.pause(); currentAudio.currentTime = 0; } catch (e) {}
      currentAudio = null;
    }
    if (currentAudioUrl) {
      try { URL.revokeObjectURL(currentAudioUrl); } catch (e) {}
      currentAudioUrl = null;
    }
    var stop = $('zsStopSpeak');
    if (stop) stop.hidden = true;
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

  function speakText(text, opts) {
    opts = opts || {};
    var clean = String(text == null ? '' : text).trim();
    if (!clean) return Promise.resolve(false);
    stopSpeaking();
    clean = clean.slice(0, 6000);
    var stopBtn = ensureStopSpeak();
    stopBtn.hidden = false;
    function finish() {
      if (stopBtn) stopBtn.hidden = true;
    }
    var eta = window.ZivoEta;
    if (!eta || typeof eta.ttsAsync !== 'function') { finish(); return Promise.resolve(false); }
    return eta.ttsAsync({ text: clean, speed: 1 }, {}).then(function (res) {
      if (!res || !res.ok || !res.data) { finish(); return false; }
      var d = res.data;
      var url = '';
      if (d.audio_b64) url = 'data:audio/wav;base64,' + d.audio_b64;
      else if (d.audio_url) url = d.audio_url;
      if (!url) { finish(); return false; }
      try {
        var audio = new Audio(url);
        currentAudio = audio;
        audio.onended = function () { if (currentAudio === audio) { currentAudio = null; finish(); } };
        audio.onerror = function () { if (currentAudio === audio) { currentAudio = null; finish(); } };
        var p = audio.play();
        if (p && p.catch) p.catch(function () { if (currentAudio === audio) { currentAudio = null; finish(); } });
        return true;
      } catch (e) { finish(); return false; }
    }).catch(function () { finish(); return false; });
  }

  /* ── Mic dictation: speech -> text in the composer ─────────────────── */

  function toggleMicDictation() {
    var btn = $('zsMicBtn');
    if (micBusy) return;
    if (micRecorder && micRecorder.state !== 'inactive') {
      stopMicRecording();
      return;
    }
    startMicRecording();
  }

  function startMicRecording() {
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function' || typeof window.MediaRecorder !== 'function') {
      toast('Voice input is not available in this browser.');
      return;
    }
    var input = $('input');
    if (input && !input.getAttribute('data-zs-placeholder')) input.setAttribute('data-zs-placeholder', input.placeholder || 'Ask anything…');
    micBusy = true;
    navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }).then(function (stream) {
      micStream = stream;
      micChunks = [];
      var types = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
      var mime = types.find(function (t) { return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t); }) || '';
      micRecorder = mime ? new window.MediaRecorder(stream, { mimeType: mime }) : new window.MediaRecorder(stream);
      micRecorder.ondataavailable = function (ev) { if (ev.data && ev.data.size) micChunks.push(ev.data); };
      micRecorder.onstop = handleMicStop;
      micRecorder.start(250);
      micBusy = false;
      var btn = $('zsMicBtn');
      if (btn) { btn.setAttribute('aria-pressed', 'true'); btn.setAttribute('aria-label', 'Stop speaking to text'); }
      if (input) input.placeholder = 'Listening… tap the mic to finish';
    }).catch(function (err) {
      micBusy = false;
      toast('Microphone unavailable: ' + ((err && err.message) || 'permission needed'));
    });
  }

  function stopMicRecording() {
    if (!micRecorder || micRecorder.state === 'inactive') return;
    try { micRecorder.stop(); } catch (e) { finishMicCleanup(); }
  }

  function finishMicCleanup() {
    micBusy = false;
    try { if (micStream) micStream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    micStream = null;
    micRecorder = null;
    var btn = $('zsMicBtn');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); btn.setAttribute('aria-label', 'Speak to type'); }
    updateMicIdlePlaceholder();
  }

  function handleMicStop() {
    var chunks = micChunks.slice();
    var type = (micRecorder && micRecorder.mimeType) || 'audio/webm';
    finishMicCleanup();
    var blob = new Blob(chunks, { type: type });
    if (!blob.size) { toast('I did not catch that. Try again.'); return; }
    var input = $('input');
    if (!window.ZivoTinyASR || typeof window.ZivoTinyASR.transcribeBlob !== 'function') {
      toast('Voice transcription is not ready yet.');
      return;
    }
    micBusy = true;
    var lang = 'en';
    try { if (typeof window.tinyVoiceLang === 'function') lang = window.tinyVoiceLang() || 'en'; } catch (e) {}
    if (input) input.placeholder = 'Turning speech into text…';
    window.ZivoTinyASR.transcribeBlob(blob, lang).then(function (res) {
      micBusy = false;
      updateMicIdlePlaceholder();
      var text = String((res && res.text) || '').replace(/\s+/g, ' ').trim();
      if (!text) { toast('I did not catch that. Try again.'); return; }
      if (input) {
        var existing = String(input.value || '').trim();
        input.value = existing ? (existing + ' ' + text) : text;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        try { if (typeof window.autosize === 'function') window.autosize(); } catch (e) {}
        try { if (typeof window.updateSend === 'function') window.updateSend(); } catch (e) {}
        try { input.focus({ preventScroll: true }); } catch (e) { try { input.focus(); } catch (err) {} }
      }
      toast('Transcribed. Edit or press Send.');
    }).catch(function () {
      micBusy = false;
      updateMicIdlePlaceholder();
      toast('Could not transcribe that recording.');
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
    var text = String(reply || '').replace(/\s+/g, ' ').trim();
    var grab = text.match(/[A-Z][^.!?]{18,110}/g) || [];
    var topic = '';
    if (grab.length) topic = grab[0].replace(/^(The|This|That|A|An|In|When|Because|Yes|No)\s+/i, '').split(/\s+/).slice(0, 8).join(' ');
    topic = topic || text.split(/\s+/).slice(0, 8).join(' ') || 'this idea';
    var templates = [
      'Why does ' + topic + ' work this way?',
      'What is a simple real-life example of ' + topic + '?',
      'How would you explain ' + topic + ' to a beginner?',
      'What happens if one piece of ' + topic + ' changes?',
      'How does ' + topic + ' connect to what I already know?',
      'Where do people usually get ' + topic + ' wrong?',
      'Can you walk through ' + topic + ' step by step?',
      'What is a common misconception about ' + topic + '?',
      'How would you test or prove ' + topic + '?',
      'What is the next harder idea after ' + topic + '?',
      'How is ' + topic + ' used in the real world?',
      'What would change if ' + topic + ' worked differently?',
      'How would you teach ' + topic + ' to a friend?',
      'What are the limits of ' + topic + '?'
    ];
    var out = [];
    templates.forEach(function (t) {
      if (out.length >= 8) return;
      if (banned[normQuestion(t)]) return;
      banned[normQuestion(t)] = true;
      out.push(t);
    });
    return out.slice(0, 8);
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
        'What is a good next question to test my understanding?'
      ];
      extraLoop: for (var i = 0; i < extras.length; i++) {
        if (out.length >= 3) break;
        if (prior.concat(out).indexOf(extras[i]) >= 0) continue extraLoop;
        out.push(extras[i]);
      }
      var n = 1;
      while (out.length < 3) out.push('What next question would help me go deeper? (' + (n++) + ')');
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
    if (row.classList.contains('is-working') || row.classList.contains('is-regenerating') || row.classList.contains('streaming-answer')) return;
    if (row.dataset && row.dataset.streaming === 'true') return;
    if (row.classList.contains('msg') && row.classList.contains('user')) return;
    var body = row.querySelector('.ai-body');
    if (!body) return;
    var reply = rowText(row);
    if (!isSubstantive(reply)) return;
    row.dataset.zsRail = '1';

    var wrap = el('div', { class: 'zs-bottom', 'data-zs-bottom': '1' });
    var stick = el('div', { class: 'zs-block zs-stick' }, [
      el('span', { class: 'zs-block-label', text: 'Make it stick' })
    ]);
    var rail = el('div', { class: 'zs-stick-row' });
    var actions = [
      ['quick', 'Quick check'],
      ['flashcards', 'Flashcards'],
      ['diagram', 'Diagram'],
      ['notes', 'Notes'],
      ['listen', 'Listen'],
      ['more', 'More']
    ];
    actions.forEach(function (pair) {
      var b = el('button', {
        type: 'button', class: 'zs-action', 'data-zs-action': pair[0], text: pair[1],
        onclick: function () { handleRailAction(row, pair[0], b); }
      });
      rail.appendChild(b);
    });
    stick.appendChild(rail);
    wrap.appendChild(stick);

    var nxt = el('div', { class: 'zs-block zs-next' }, [
      el('span', { class: 'zs-block-label', text: 'What next?' }),
      el('div', { class: 'zs-next-list' })
    ]);
    var moreQ = el('button', {
      type: 'button', class: 'zs-next-more', text: 'More questions ↻',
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
      var rows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer)');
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

  function handleRailAction(row, action, btn) {
    if (action === 'quick') { openQuickCheck(row, btn); return; }
    if (action === 'flashcards') { openFlashcards(row, btn); return; }
    if (action === 'diagram') { openToolArea('diagrams'); return; }
    if (action === 'notes') { openToolArea('notes'); return; }
    if (action === 'listen') { speakText(rowText(row), { manual: true }); return; }
    if (action === 'more') { openToolArea('tools'); return; }
  }

  function openToolArea(page) {
    if (activeOverlay) closeOverlay();
    try { closeSidebarOverlays(); } catch (e) {}
    goPage(page);
  }

  function scanThreadForRails() {
    qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer)').forEach(function (row) {
      if (!row.dataset.zsRail && !row.querySelector('.zs-bottom')) makeRail(row);
    });
    // Remove rails from rows that no longer need them (e.g. working placeholders).
    qsa('#thread .msg.ai.is-working .zs-bottom, #thread .msg.ai .zs-hidden-legacy').forEach(function (n) { n.remove(); });
  }

  function latestReadyReplyRow() {
    var rows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer)').filter(function (r) { return isSubstantive(rowText(r)); });
    return rows.length ? rows[rows.length - 1] : null;
  }

  /* ── Focused study overlay: Quick check & Flashcards ────────────────── */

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
      if (ev.key === 'Escape' && activeOverlay) { ev.preventDefault(); closeOverlay(); }
    };
    document.addEventListener('keydown', overlayKeyHandler);
  }

  function setOverlay(content) {
    var ov = ensureOverlay();
    ov.textContent = '';
    ov.appendChild(content);
    ov.hidden = false;
    activeOverlay = content;
    ensureOverlayEscape();
    var closeBtn = content.querySelector('.zs-close');
    if (closeBtn) { try { closeBtn.focus({ preventScroll: true }); } catch (e) {} }
  }

  function closeOverlay() {
    var ov = $('zsToolOverlay');
    if (ov) ov.hidden = true;
    activeOverlay = null;
  }

  function panelShell(kicker, title, sub, body) {
    var panel = el('div', { class: 'zs-panel', role: 'document' });
    var head = el('div', { class: 'zs-panel-head' }, [
      el('div', {}, [
        el('p', { class: 'zs-panel-kicker', text: kicker }),
        el('h2', { class: 'zs-panel-title', text: title }),
        sub ? el('p', { class: 'zs-panel-sub', text: sub }) : null
      ]),
      el('button', { type: 'button', class: 'zs-close', text: 'Close', onclick: closeOverlay })
    ]);
    panel.appendChild(head);
    if (body) panel.appendChild(body);
    return panel;
  }

  function panelLoading(msg) {
    return panelShell('Study tool', 'One moment', '', el('div', { class: 'zs-panel-loading', text: msg || 'Preparing…' }));
  }

  function openQuickCheck(row, btn) {
    if (!row) return;
    var ctx = rowContext(row);
    if (!ctx.reply) { toast('Ask a question in chat first.'); return; }
    setOverlay(panelLoading('Writing a quick check from this answer…'));
    postJson('/api/study/quick_check', {
      session_id: ctx.sessionId || undefined,
      message_id: ctx.messageId || undefined,
      question: ctx.question,
      reply: ctx.reply
    }).then(function (res) {
      if (!res || !res.check_id || !Array.isArray(res.options)) throw new Error('Could not create a quick check.');
      renderQuickCheck(row, btn, ctx, res);
    }).catch(function (err) {
      setOverlay(panelShell('Quick check', 'Could not start a check', (err && err.message) || ''));
    });
  }

  function renderQuickCheck(row, btn, ctx, check) {
    var started = Date.now();
    var answer = null;
    var options = Array.isArray(check.options) ? check.options.slice(0, 4) : [];
    var body = el('div');
    body.appendChild(el('p', { class: 'zs-question', text: check.question || 'Quick check' }));
    var list = el('div', { class: 'zs-options' });
    var letters = ['A', 'B', 'C', 'D'];
    var feedback = el('div', { class: 'zs-feedback', hidden: true });
    var answered = false;
    options.forEach(function (opt, idx) {
      var b = el('button', { type: 'button', class: 'zs-option', 'data-index': idx }, [
        el('span', { class: 'zs-option-letter', text: letters[idx] || '?' }),
        el('span', { text: String(opt) })
      ]);
      b.addEventListener('click', function () {
        if (answered) return;
        answered = true;
        answer = idx;
        qsa('.zs-option', list).forEach(function (x) { x.disabled = true; });
        postJson('/api/study/quick_check_answer', {
          session_id: ctx.sessionId || '',
          check_id: check.check_id,
          selected: idx,
          elapsed_ms: Math.max(0, Date.now() - started)
        }).then(function (res) {
          var correct = res && res.correct === true;
          var correctIdx = Number(res && res.correct_answer);
          qsa('.zs-option', list).forEach(function (x, i) {
            if (i === correctIdx) x.classList.add('is-correct');
            else if (i === idx && !correct) x.classList.add('is-wrong');
            else if (i !== idx) x.classList.add('is-muted');
          });
          feedback.hidden = false;
          feedback.className = 'zs-feedback ' + (correct ? 'is-correct' : 'is-wrong');
          feedback.textContent = '';
          feedback.appendChild(el('strong', { text: correct ? 'Correct.' : 'Not quite.' }));
          feedback.appendChild(el('div', { text: (res && res.explanation) || '' }));
          if (res && res.review_summary && typeof window.updateReviewBadgeFromSummary === 'function') {
            try { window.updateReviewBadgeFromSummary(res.review_summary); } catch (e) {}
          }
          if (btn) { btn.classList.add('is-done'); btn.textContent = correct ? 'Quick check ✓' : 'Quick check'; }
        }).catch(function (err) {
          feedback.hidden = false;
          feedback.className = 'zs-feedback is-wrong';
          feedback.textContent = 'Could not grade that answer: ' + ((err && err.message) || 'try again.');
        });
      });
      list.appendChild(b);
    });
    body.appendChild(list);
    body.appendChild(feedback);
    var panel = panelShell('Make it stick', 'Quick check', 'One question from the answer above.', body);
    panel.appendChild(el('div', { class: 'zs-panel-actions' }, [
      el('button', { type: 'button', class: 'zs-btn-primary', text: 'Another check', onclick: function () { openQuickCheck(row, btn); } })
    ]));
    setOverlay(panel);
  }

  function openFlashcards(row, btn) {
    if (!row) return;
    var ctx = rowContext(row);
    if (!ctx.reply) { toast('Ask a question in chat first.'); return; }
    setOverlay(panelLoading('Making a few flashcards from this answer…'));
    postJson('/api/study/flashcards', {
      session_id: ctx.sessionId || undefined,
      message_id: ctx.messageId || undefined,
      question: ctx.question,
      reply: ctx.reply,
      count: 4
    }).then(function (res) {
      var cards = Array.isArray(res && res.cards) ? res.cards.filter(function (c) { return c && c.front && c.back; }) : [];
      if (!cards.length) throw new Error('Could not create flashcards from this answer.');
      renderDeck(row, btn, ctx, res, cards);
    }).catch(function (err) {
      setOverlay(panelShell('Flashcards', 'Could not make flashcards', (err && err.message) || ''));
    });
  }

  function renderDeck(row, btn, ctx, deck, cards) {
    var idx = 0;
    var flipped = false;
    var busy = false;
    var remembered = 0;
    var body = el('div');
    function render() {
      body.textContent = '';
      if (idx >= cards.length) {
        body.appendChild(el('p', { class: 'zs-question', text: 'Deck complete.' }));
        body.appendChild(el('p', { class: 'zs-panel-sub', text: remembered + ' of ' + cards.length + ' marked as known. Saved for your next review.' }));
        if (btn) { btn.classList.add('is-done'); btn.textContent = 'Flashcards ✓'; }
        return;
      }
      var card = cards[idx];
      body.appendChild(el('p', { class: 'zs-deck-progress', text: 'Card ' + (idx + 1) + ' of ' + cards.length }));
      var fc = el('button', { type: 'button', class: 'zs-flashcard', 'aria-label': flipped ? 'Answer shown. Tap to show question.' : 'Tap to show answer' }, [
        el('span', { class: 'zs-fc-hint', text: flipped ? 'Answer' : 'Question' }),
        el('span', { class: 'zs-fc-text', text: flipped ? card.back : card.front }),
        el('span', { class: 'zs-fc-hint', text: flipped ? 'Tap to see the question again' : 'Tap to show the answer' })
      ]);
      fc.addEventListener('click', function () { flipped = !flipped; render(); });
      body.appendChild(fc);
      if (flipped) {
        var gradeRow = el('div', { class: 'zs-grade-row' });
        gradeRow.appendChild(el('button', {
          type: 'button', class: 'zs-btn-quiet', text: 'Again',
          onclick: function () { gradeCard('again'); }
        }));
        gradeRow.appendChild(el('button', {
          type: 'button', class: 'zs-btn-primary', text: 'Got it',
          onclick: function () { gradeCard('good'); remembered += 1; }
        }));
        body.appendChild(gradeRow);
      }
    }
    function gradeCard(grade) {
      if (busy) return;
      busy = true;
      var card = cards[idx];
      var itemId = card && card.id ? Number(card.id) : null;
      var done = function () { busy = false; flipped = false; idx += 1; render(); };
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
    var panel = panelShell('Make it stick', title, sub, body);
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

  function enhanceToolsArea() {
    var host = $('pageTools');
    if (!host) return;
    var title = host.querySelector('.tools-page-title');
    if (title && title.textContent !== 'Tools') title.textContent = 'Tools';
    var sub = host.querySelector('.tools-page-sub');
    if (sub) sub.textContent = 'Every Zivo tool in its own space. Chat stays a calm study assistant.';
    if (host.dataset.zsExtras === '1') return;
    host.dataset.zsExtras = '1';
    var extra = el('section', { class: 'zs-tools-extra' }, [
      el('h2', { class: 'tools-section-title', text: 'Quick access' })
    ]);
    var grid = el('div', { class: 'zs-tools-extra-grid' });
    [
      ['Saved excerpts', function () { var b = $('savedOpenBtn'); if (b) b.click(); }],
      ['Files & uploads', function () { var b = $('filesOpenBtn'); if (b) b.click(); }],
      ['Check the AI', function () { try { if (window.ZivoAgiVerify && window.ZivoAgiVerify.open) window.ZivoAgiVerify.open('verify'); } catch (e) {} }],
      ['Signed proofs', function () { try { if (window.ZivoAgiVerify && window.ZivoAgiVerify.open) window.ZivoAgiVerify.open('proofs'); } catch (e) {} }],
      ['Dictation speed log', function () { var b = $('dictationBtn'); if (b) b.click(); }]
    ].forEach(function (pair) {
      grid.appendChild(el('button', { type: 'button', class: 'zs-tools-extra-btn', text: pair[0], onclick: pair[1] }));
    });
    extra.appendChild(grid);
    host.insertBefore(extra, host.querySelector('.tools-sections') || null);
  }

  function enhanceReviewRoom() {
    var sub = $('reviewSub');
    if (sub) sub.textContent = 'Due quick checks and flashcards. One card at a time.';
    var mapTab = $('reviewTabMap');
    if (mapTab) mapTab.hidden = true;
    var title = $('reviewTitle');
    if (title) title.textContent = 'Review';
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
        var aiRows = qsa('#thread .msg.ai:not(.is-working):not(.streaming-answer)');
        var newest = aiRows.length ? aiRows[aiRows.length - 1] : null;
        scanThreadForRails();
        if (newest && newest.dataset.history !== '1' && newest.dataset.zsSpoken !== '1' && speakReplies) {
          newest.dataset.zsSpoken = '1';
          speakText(rowText(newest), { auto: true });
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

  function init() {
    if (document.body && document.body.dataset.zsSimple === '1') return;
    if (document.body) document.body.dataset.zsSimple = '1';
    buildSidebar();
    buildTopbar();
    updateWelcomeCopy();
    buildComposer();
    enhanceToolsArea();
    enhanceReviewRoom();
    observeThread();
    hookSpeakOnNewReplies();
    scheduleComposerFit();
    window.addEventListener('resize', scheduleComposerFit);
    window.addEventListener('orientationchange', scheduleComposerFit);
    document.addEventListener('zivo-nav-page', function () {
      setTimeout(function () { enhanceToolsArea(); enhanceReviewRoom(); }, 30);
    });
    // Enhance tools/review when their page opens via navigatePage.
    var origNav = window.navigatePage;
    if (typeof origNav === 'function' && !window.__zsNavWrapped) {
      window.__zsNavWrapped = true;
      window.navigatePage = function (page, opts) {
        var r = origNav.apply(this, arguments);
        setTimeout(function () { enhanceToolsArea(); enhanceReviewRoom(); }, 20);
        return r;
      };
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  // Some feature scripts finish on DOMContentLoaded; run once more after load
  // without duplicating (guarded by body.dataset.zsSimple and element flags).
  window.addEventListener('load', function () {
    try { buildSidebar(); buildTopbar(); buildComposer(); enhanceToolsArea(); enhanceReviewRoom(); scanThreadForRails(); scheduleComposerFit(); } catch (e) {}
  });

  window.ZivoStudyChat = {
    quickCheckFromLatest: quickCheckFromLatest,
    flashcardsFromLatest: flashcardsFromLatest,
    openTool: openToolArea,
    speakText: function (text) { return speakText(text, { manual: true }); },
    stopSpeaking: stopSpeaking,
    isSpeakingEnabled: function () { return speakReplies; },
    refreshRails: scanThreadForRails,
    state: function () {
      return {
        speakReplies: speakReplies,
        sidebarBuilt: !!(document.body && document.body.dataset.zsSimple === '1'),
        overlayOpen: !!($('zsToolOverlay') && !$('zsToolOverlay').hidden)
      };
    }
  };
})();
