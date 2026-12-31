/*!
 * ZivoUpload - self-contained attachment UI for the Zivo tutor composer.
 * No dependencies. Exposes window.ZivoUpload.
 *
 * ---------------------------------------------------------------------------
 * WIRE-UP in web/index.html (4 small edits; no other JS changes needed)
 * ---------------------------------------------------------------------------
 * 1. In <head>, after the existing <style>...</style>:
 *      <link rel="stylesheet" href="/upload.css">
 *
 * 2. Before the main inline <script> (the one starting with "const $ = id => ..."):
 *      <script src="/upload.js"></script>
 *
 * 3. At the end of the main inline <script>:
 *      window.ZivoUpload.initUploadUI({ composerEl: document.querySelector('.composer') });
 *
 * 4. In doChat(payload), immediately after "if (inflight) return; inflight = true;":
 *      const att = window.ZivoUpload.consumeAttachmentIds();
 *      if (att.length) payload = Object.assign({}, payload, { attachments: att });
 *
 *    That single spot covers text sends AND voice sends (both go through doChat).
 *    Attachments are sent as the top-level JSON field: { session_id, text?, attachments: [id, ...] }.
 *
 * The server must also serve /upload.js and /upload.css and implement
 * POST /api/upload  { filename, mime, b64 } -> { ok:true, id, filename, chars, preview }.
 *
 * RECOMMENDED (optional): keep Send disabled while a file is uploading and allow
 * an attachments-only message. In updateSend():
 *      sendBtn.disabled = state !== 'idle' || window.ZivoUpload.isUploading() ||
 *        !(input.value.trim() || window.ZivoUpload.hasReadyAttachments());
 *   document.querySelector('.composer').addEventListener('zivo-upload-change', updateSend);
 * In submitFromInput(), allow an empty textarea when there are ready attachments,
 * and pass text: v || '' to doChat. (Only do this if /api/chat/async accepts an empty text
 * when attachments are present.)
 *
 * ---------------------------------------------------------------------------
 * Public API (window.ZivoUpload)
 * ---------------------------------------------------------------------------
 *   initUploadUI({ composerEl, fileInputEl?, uploadUrl?, accept?, maxFileBytes?,
 *                  maxFiles?, uploadTimeoutMs?, dragAndDrop?, onChange?, onError? })
 *       Adds the + button, a hidden multiple file input, and the chip tray.
 *       composerEl accepts an Element or a selector string. Calling it again for the
 *       same composer is a no-op; calling it for a new composer replaces the old UI.
 *       Returns the ZivoUpload API object. Options:
 *         uploadUrl         default '/api/upload'
 *         accept            default '.pdf,.txt,.md,.docx,image/*'
 *         maxFileBytes      default 1024 * 1024 * 1024 (1 GB)
 *         maxFiles          default 8 (total chips currently in the tray)
 *         uploadTimeoutMs   default 600000
 *         dragAndDrop       default true
 *         onChange(state)   called after every attachment state change
 *         onError(message, item) called when a file is rejected or an upload fails
 *
 *   consumeAttachmentIds() -> [id, ...]
 *       Returns the ids of all READY uploads for the next send and removes those
 *       chips. Call once per send (e.g. inside doChat). Pending uploads and error
 *       chips are left in the tray; a second call without new uploads returns [].
 *       Ids are returned exactly as /api/upload sent them.
 *
 *   peekAttachmentIds() / getAttachmentIds() -> [id, ...] (no side effects)
 *   hasReadyAttachments() -> boolean     at least one successful upload is waiting
 *   isUploading() -> boolean             at least one upload is in flight
 *   hasAttachments() -> boolean          any chips exist (uploading, ready, or error)
 *   getState() -> { items, ids, uploading, uploadingCount, readyCount, total, maxFiles }
 *   addFiles(files) -> Promise            add File/FileList objects programmatically
 *   removeAttachment(uid) -> boolean      remove one chip by uid (see getState().items)
 *   clearAttachments()                    abort uploads, remove all chips, forget ids
 *   destroyUploadUI()                     remove UI + listeners, reset state
 *
 *   Event: 'zivo-upload-change' on the composer element (bubbles), detail = getState().
 *   Convenience accessors: getElements() -> { composerEl, buttonEl, fileInputEl, trayEl,
 *   listEl, noticeEl } (buttonEl/fileInputEl are useful for disabling in setState()).
 * ---------------------------------------------------------------------------
 * The component never touches textarea/send listeners or sendBtn.disabled: it only
 * adds its own nodes and listeners, so existing typing/voice/send logic keeps working.
 */
(function () {
  'use strict';

  var VERSION = '1.0.0';
  var DEFAULT_ACCEPT = '.pdf,.docx,.pptx,.xlsx,.epub,.txt,.md,.csv,.tsv,.json,.html,.htm,.mp3,.m4a,.wav,.webm,.ogg,image/*';
  var DOC_EXTENSIONS = ['.pdf', '.docx', '.pptx', '.xlsx', '.epub', '.txt', '.md', '.csv', '.tsv', '.json', '.html', '.htm'];
  var IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.heic', '.heif', '.bmp'];
  var AUDIO_EXTENSIONS = ['.mp3', '.m4a', '.wav', '.webm', '.ogg'];
  var MIME_BY_EXTENSION = {
    '.pdf': 'application/pdf',
    '.txt': 'text/plain',
    '.md': 'text/markdown',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.epub': 'application/epub+zip',
    '.csv': 'text/csv',
    '.tsv': 'text/tab-separated-values',
    '.json': 'application/json',
    '.html': 'text/html',
    '.htm': 'text/html',
    '.mp3': 'audio/mpeg',
    '.m4a': 'audio/mp4',
    '.wav': 'audio/wav',
    '.webm': 'audio/webm',
    '.ogg': 'audio/ogg',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.heic': 'image/heic',
    '.heif': 'image/heif',
    '.bmp': 'image/bmp'
  };
  var DEFAULTS = {
    uploadUrl: '/api/upload',
    accept: DEFAULT_ACCEPT,
    maxFileBytes: 1024 * 1024 * 1024,
    maxFiles: 8,
    uploadTimeoutMs: 600000,
    dragAndDrop: true,
    onChange: null,
    onError: null
  };

  var config = null;
  var els = { composer: null, button: null, input: null, tray: null, list: null, notice: null, live: null };
  var items = [];
  var listeners = [];
  var seq = 0;
  var initialized = false;
  var ownsInput = false;
  var noticeTimer = 0;
  var dragDepth = 0;

  function copyDefaults() {
    var out = {};
    for (var k in DEFAULTS) {
      if (Object.prototype.hasOwnProperty.call(DEFAULTS, k)) out[k] = DEFAULTS[k];
    }
    return out;
  }

  function normalizeConfig(options) {
    var out = copyDefaults();
    if (options) {
      for (var key in options) {
        if (Object.prototype.hasOwnProperty.call(options, key) && options[key] !== undefined) out[key] = options[key];
      }
    }
    if (!out.uploadUrl) out.uploadUrl = DEFAULTS.uploadUrl;
    if (!out.accept) out.accept = DEFAULTS.accept;
    if (!(typeof out.maxFiles === 'number' && out.maxFiles > 0)) out.maxFiles = DEFAULTS.maxFiles;
    if (!(typeof out.maxFileBytes === 'number' && out.maxFileBytes > 0)) out.maxFileBytes = DEFAULTS.maxFileBytes;
    if (!(typeof out.uploadTimeoutMs === 'number' && out.uploadTimeoutMs >= 0)) out.uploadTimeoutMs = DEFAULTS.uploadTimeoutMs;
    out.dragAndDrop = out.dragAndDrop !== false;
    out.onChange = typeof out.onChange === 'function' ? out.onChange : null;
    out.onError = typeof out.onError === 'function' ? out.onError : null;
    return out;
  }

  function bind(target, type, fn) {
    target.addEventListener(type, fn, false);
    listeners.push(function () { target.removeEventListener(type, fn, false); });
  }

  function announce(text) {
    if (!els.live || !text) return;
    els.live.textContent = text;
  }

  function extOf(name) {
    var s = String(name || '').toLowerCase();
    var dot = s.lastIndexOf('.');
    return dot >= 0 ? s.slice(dot) : '';
  }

  function isAllowedFile(file) {
    var mime = String((file && file.type) || '').toLowerCase();
    var ext = extOf(file && file.name);
    if (mime.indexOf('image/') === 0 || mime.indexOf('audio/') === 0) return true;
    if (DOC_EXTENSIONS.indexOf(ext) !== -1) return true;
    if (IMAGE_EXTENSIONS.indexOf(ext) !== -1) return true;
    if (AUDIO_EXTENSIONS.indexOf(ext) !== -1) return true;
    return false;
  }

  function guessMime(file) {
    var mime = String((file && file.type) || '').toLowerCase();
    if (mime) return mime;
    return MIME_BY_EXTENSION[extOf(file && file.name)] || 'application/octet-stream';
  }

  function formatBytes(bytes) {
    if (typeof bytes !== 'number' || !isFinite(bytes) || bytes < 0) return '';
    if (bytes < 1024) return Math.round(bytes) + ' B';
    if (bytes < 1024 * 1024) return (Math.round(bytes / 1024 * 10) / 10) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (Math.round(bytes / (1024 * 1024) * 10) / 10) + ' MB';
    return (Math.round(bytes / (1024 * 1024 * 1024) * 10) / 10) + ' GB';
  }

  function formatCount(n) {
    if (typeof n !== 'number' || !isFinite(n) || n <= 0) return '';
    try { return Math.round(n).toLocaleString('en-US'); } catch (e) { return String(Math.round(n)); }
  }

  function validationError(file) {
    if (!file || typeof file.name !== 'string' || !file.name) return 'That doesn’t look like a file I can read.';
    if (!isAllowedFile(file)) return 'Unsupported file type. Use PDF, DOCX, PPTX, XLSX, EPUB, TXT, MD, CSV, TSV, JSON, HTML, audio, or an image.';
    if (file.size === 0) return 'This file is empty.';
    if (typeof file.size === 'number' && file.size > config.maxFileBytes) return 'File is too large (max ' + formatBytes(config.maxFileBytes) + ').';
    return '';
  }

  function toFileArray(input) {
    var out = [];
    if (!input) return out;
    if (typeof input.length === 'number') {
      for (var i = 0; i < input.length; i++) out.push(input[i]);
      return out;
    }
    if (typeof Symbol !== 'undefined' && Symbol.iterator && typeof input[Symbol.iterator] === 'function') {
      try { return Array.from(input); } catch (e) { return out; }
    }
    out.push(input);
    return out;
  }

  function uploadErrorMessage(err, timedOut) {
    if (timedOut) return 'Upload timed out. Try again.';
    if (err && err.name === 'AbortError') return 'Upload cancelled.';
    var msg = err && err.message ? String(err.message) : '';
    if (err && err.name === 'TypeError' && /fetch|network|load/i.test(msg)) {
      return 'Couldn’t reach the server. Check Zivo is running and try again.';
    }
    return msg || 'Upload failed. Try again.';
  }

  function newItem(file) {
    seq += 1;
    return {
      uid: 'zivo-upload-' + seq,
      file: file,
      name: (file && file.name) ? String(file.name) : 'File',
      size: (file && typeof file.size === 'number') ? file.size : 0,
      status: 'uploading',
      id: null,
      documentId: null,
      format: '',
      pages: null,
      ocrConfidence: null,
      deduped: false,
      durable: false,
      lowOcr: false,
      chars: null,
      preview: '',
      error: '',
      retryable: false,
      jobId: null,
      jobStatus: '',
      jobProgress: 0,
      kind: '',
      controller: null,
      timeoutId: 0,
      dom: null
    };
  }

  function updateTrayVisibility() {
    if (!els.tray) return;
    var noticeVisible = !!(els.notice && !els.notice.hidden && els.notice.textContent);
    els.tray.hidden = items.length === 0 && !noticeVisible;
  }

  function snapshot() {
    var ready = 0, uploading = 0;
    var list = [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (it.status === 'ready') ready += 1;
      else if (it.status === 'uploading') uploading += 1;
      list.push({
        uid: it.uid,
        name: it.name,
        size: it.size,
        status: it.status,
        id: it.status === 'ready' ? it.id : null,
        documentId: it.documentId || null,
        format: it.format || '',
        pages: it.pages,
        ocrConfidence: it.ocrConfidence,
        deduped: !!it.deduped,
        durable: !!it.durable,
        lowOcr: !!it.lowOcr,
        chars: it.chars,
        preview: it.preview || '',
        error: it.error || '',
        retryable: !!it.retryable
      });
    }
    return {
      items: list,
      ids: peekAttachmentIds(),
      uploading: uploading > 0,
      uploadingCount: uploading,
      readyCount: ready,
      total: items.length,
      maxFiles: config ? config.maxFiles : DEFAULTS.maxFiles
    };
  }

  function emitChange() {
    updateTrayVisibility();
    var detail = snapshot();
    if (els.composer) {
      try {
        var ev;
        if (typeof window.CustomEvent === 'function') {
          ev = new window.CustomEvent('zivo-upload-change', { detail: detail, bubbles: true });
        } else {
          ev = document.createEvent('CustomEvent');
          ev.initCustomEvent('zivo-upload-change', true, false, detail);
        }
        els.composer.dispatchEvent(ev);
      } catch (e) { /* a listener/event failure must never stop uploads */ }
    }
    if (config && typeof config.onChange === 'function') {
      try { config.onChange(detail); } catch (e) { if (window.console) console.error('[ZivoUpload] onChange failed', e); }
    }
  }

  function reportError(message, item) {
    if (config && typeof config.onError === 'function') {
      try { config.onError(message, { uid: item.uid, name: item.name, status: item.status }); } catch (e) {}
    }
    if (window.console && console.warn) console.warn('[ZivoUpload] ' + message + ' (' + item.name + ')');
  }

  function showNotice(text) {
    if (!els.notice) return;
    if (window.ZivoAuth && typeof window.ZivoAuth.setLinkedText === 'function') {
      try { window.ZivoAuth.setLinkedText(els.notice, text, window.ZivoAuth.signInUrl()); }
      catch (e) { els.notice.textContent = text; }
    } else {
      els.notice.textContent = text;
    }
    els.notice.hidden = false;
    if (els.tray) els.tray.hidden = false;
    if (noticeTimer) clearTimeout(noticeTimer);
    noticeTimer = setTimeout(hideNotice, 6000);
  }

  function hideNotice() {
    if (noticeTimer) { clearTimeout(noticeTimer); noticeTimer = 0; }
    if (els.notice) { els.notice.hidden = true; els.notice.textContent = ''; }
    updateTrayVisibility();
  }

  function peekAttachmentIds() {
    var ids = [];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (it.status === 'ready' && it.id !== null && it.id !== undefined && it.id !== '') {
        if (ids.indexOf(it.id) === -1) ids.push(it.id);
      }
    }
    return ids;
  }

  function hasReadyAttachments() {
    for (var i = 0; i < items.length; i++) if (items[i].status === 'ready') return true;
    return false;
  }

  function isUploading() {
    for (var i = 0; i < items.length; i++) if (items[i].status === 'uploading') return true;
    return false;
  }

  function hasAttachments() { return items.length > 0; }

  function getState() { return snapshot(); }

  function getElements() {
    return {
      composerEl: els.composer,
      buttonEl: els.button,
      fileInputEl: els.input,
      trayEl: els.tray,
      listEl: els.list,
      noticeEl: els.notice
    };
  }

  function retryItem(item) {
    if (!item || item.status !== 'error' || !item.retryable) return;
    startUpload(item);
  }

  function emitUploadPreview(item) {
    if (!item || item.status !== 'ready' || !item.documentId) return;
    var detail = { uid: item.uid, documentId: item.documentId, name: item.name, preview: item.preview || '', ocrConfidence: item.ocrConfidence, lowOcr: !!item.lowOcr };
    if (!els.composer) return;
    try {
      var evR;
      if (typeof window.CustomEvent === 'function') evR = new window.CustomEvent('zivo-upload-review', { detail: detail, bubbles: true });
      else { evR = document.createEvent('CustomEvent'); evR.initCustomEvent('zivo-upload-review', true, false, detail); }
      els.composer.dispatchEvent(evR);
    } catch (e) {}
  }


  function pollUploadJob(jobId, maxWaitMs) {
    var deadline = Date.now() + (maxWaitMs || 300000);
    function step() {
      if (Date.now() >= deadline) {
        return Promise.reject(new Error('Still working in the background. Check Study jobs on Today.'));
      }
      return fetch('/api/jobs/' + encodeURIComponent(String(jobId)), { cache: 'no-store' })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, data: d }; }); })
        .then(function (res) {
          if (!res.ok || !res.data || !res.data.ok || !res.data.job) {
            throw new Error((res.data && res.data.error) || 'Could not check background job status.');
          }
          var job = res.data.job;
          if (job.status === 'ready') return job.result || {};
          if (job.status === 'failed' || job.status === 'cancelled') {
            throw new Error(job.error || 'Could not build a study set from that file.');
          }
          return new Promise(function (resolve) { setTimeout(resolve, 1500); }).then(step);
        });
    }
    return step();
  }

  function startUploadStudySet(item) {
    if (!item || item.status !== 'ready' || !item.documentId || item._studying) return;
    item._studying = true;
    updateChip(item);
    var base = String(item.name || 'Study set').replace(/\.[A-Za-z0-9]{1,8}$/, '').replace(/[_-]+/g, ' ').trim().slice(0, 80) || 'Study set';
    fetch('/api/quiz_packs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document_ids: [String(item.documentId)], count: 5, title: base, topic: base, async: true })
    }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, status: r.status, data: d }; }); })
      .then(function (res) {
        if (!res.ok || !res.data || !res.data.ok) {
          throw new Error((res.data && res.data.error) || 'Could not build a study set from that file.');
        }
        if (res.data.job_id && res.data.status !== 'ready') {
          if (typeof window.toast === 'function') window.toast('Building study set in the background. You can close this page anytime.');
          return pollUploadJob(res.data.job_id);
        }
        return res.data;
      })
      .then(function (payload) {
        item._studying = false;
        var total = Number(payload && payload.total_items) || 0;
        if (typeof window.toast === 'function') window.toast('Study set ready: ' + total + ' questions added to Practice and Review.');
        try { if (typeof window.refreshReviewBadge === 'function') window.refreshReviewBadge(); } catch (e) {}
        if (item.dom) item.dom.meta.textContent += ' · Study set ready';
        updateChip(item);
        try { if (typeof window.openReviewOverlay === 'function') window.openReviewOverlay('review'); } catch (e) {}
      }).catch(function (err) {
        item._studying = false;
        if (typeof window.toast === 'function') window.toast((err && err.message) || 'Could not build a study set from that file.');
        updateChip(item);
      });
  }

  function appendChip(item) {
    var root = document.createElement('li');
    root.className = 'zivo-upload-chip';
    root.setAttribute('role', 'listitem');
    root.setAttribute('data-uid', item.uid);

    var icon = document.createElement('span');
    icon.className = 'zivo-upload-chip-icon';
    icon.setAttribute('aria-hidden', 'true');

    var text = document.createElement('span');
    text.className = 'zivo-upload-chip-text';
    var name = document.createElement('span');
    name.className = 'zivo-upload-chip-name';
    var meta = document.createElement('span');
    meta.className = 'zivo-upload-chip-meta';
    text.appendChild(name);
    text.appendChild(meta);

    var openBtn = document.createElement('button');
    openBtn.type = 'button';
    openBtn.className = 'zivo-upload-chip-open';
    openBtn.textContent = 'Open';
    openBtn.hidden = true;
    openBtn.setAttribute('aria-label', 'Open ' + item.name);
    openBtn.title = 'Open file preview';
    openBtn.addEventListener('click', function (e) { e.stopPropagation(); emitUploadPreview(item); });

    var studyBtn = document.createElement('button');
    studyBtn.type = 'button';
    studyBtn.className = 'zivo-upload-chip-open zivo-upload-chip-study';
    studyBtn.textContent = 'Study';
    studyBtn.hidden = true;
    studyBtn.setAttribute('aria-label', 'Build a 5-question study set from ' + item.name);
    studyBtn.title = 'Build a 5-question study set and add it to Review';
    studyBtn.addEventListener('click', function (e) { e.stopPropagation(); startUploadStudySet(item); });

    var review = document.createElement('button');
    review.type = 'button';
    review.className = 'zivo-upload-chip-review';
    review.hidden = true;
    review.setAttribute('aria-label', 'Review extracted text');
    review.title = 'Review extracted text and OCR confidence';
    review.innerHTML = '<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 5.5v4h4"/></svg>';
    review.addEventListener('click', function (e) { if (e) e.stopPropagation(); emitUploadPreview(item); });

    var retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'zivo-upload-chip-retry';
    retry.textContent = 'Retry';
    retry.hidden = true;
    retry.addEventListener('click', function (e) { if (e) e.stopPropagation(); retryItem(item); });

    var remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'zivo-upload-chip-remove';
    remove.textContent = '×';
    remove.addEventListener('click', function (e) { if (e) e.stopPropagation(); removeItem(item); });

    root.addEventListener('click', function (e) {
      if (item.status !== 'ready' || !item.documentId) return;
      if (e.target && e.target.closest && e.target.closest('button')) return;
      emitUploadPreview(item);
    });

    root.appendChild(icon);
    root.appendChild(text);
    root.appendChild(studyBtn);
    root.appendChild(openBtn);
    root.appendChild(review);
    root.appendChild(retry);
    root.appendChild(remove);

    item.dom = { root: root, icon: icon, name: name, meta: meta, open: openBtn, study: studyBtn, retry: retry, review: review, remove: remove };
    if (els.list) els.list.appendChild(root);
    updateChip(item);
  }

  function updateChip(item) {
    var d = item.dom;
    if (!d) return;
    var status = item.status;
    d.root.setAttribute('data-status', status);
    d.root.setAttribute('aria-busy', status === 'uploading' ? 'true' : 'false');
    var canOpen = !!(status === 'ready' && item.documentId);
    if (d.open) {
      d.open.hidden = !canOpen;
      if (canOpen) d.open.setAttribute('aria-label', 'Open ' + item.name);
    }
    if (d.study) {
      d.study.hidden = !canOpen;
      d.study.disabled = !!item._studying || !canOpen;
      d.study.textContent = item._studying ? 'Building…' : 'Study';
      if (canOpen) d.study.setAttribute('aria-label', (item._studying ? 'Building study set for ' : 'Build a 5-question study set from ') + item.name);
    }
    if (canOpen) d.root.setAttribute('data-openable', 'true');
    else d.root.removeAttribute('data-openable');
    d.name.textContent = item.name;
    d.name.title = item.name;
    d.remove.setAttribute('aria-label', 'Remove ' + item.name);
    d.remove.title = 'Remove ' + item.name;

    if (status === 'uploading') {
      if (item.jobId) {
        d.meta.textContent = (item.jobStatus === 'running' ? (item.kind === 'audio' ? 'Transcribing' : 'Reading') : 'Queued') + (item.jobProgress ? (' ' + item.jobProgress + '%') : '') + '…';
      } else {
        d.meta.textContent = 'Uploading…';
      }
      d.root.title = item.name + (item.size ? ' · ' + formatBytes(item.size) : '');
      d.retry.hidden = true;
      if (d.review) d.review.hidden = true;
      d.root.removeAttribute('data-attachment-id');
    } else if (status === 'ready') {
      var fmtLabel = item.format ? String(item.format).toUpperCase() + ' · ' : '';
      if (item.lowOcr) {
        d.meta.textContent = fmtLabel + 'OCR ' + (item.ocrConfidence !== null && item.ocrConfidence !== undefined ? Math.round(Number(item.ocrConfidence)) + '%' : 'text') + ' · check text';
      } else if (item.deduped) {
        d.meta.textContent = fmtLabel + 'Already on your shelf' + ((item.chars !== null && item.chars > 0) ? (' · ' + formatCount(item.chars) + ' chars') : '');
      } else {
        var metaParts = [fmtLabel + ((item.chars !== null && item.chars > 0) ? (formatCount(item.chars) + ' chars') : 'Ready')];
        if (item.durable) metaParts.push('Saved');
        d.meta.textContent = metaParts.join(' · ');
      }
      d.root.title = (item.preview ? ('Preview: ' + item.preview) : (item.name + (item.size ? ' · ' + formatBytes(item.size) : ''))) + (canOpen ? ' · Click to open' : '');
      d.retry.hidden = true;
      var canReview = !!item.documentId && item.ocrConfidence !== null && item.ocrConfidence !== undefined && Number(item.ocrConfidence) < 85;
      if (d.review) d.review.hidden = !canReview;
      if (item.lowOcr) d.root.setAttribute('data-ocr', 'low');
      else d.root.removeAttribute('data-ocr');
      if (item.id !== null && item.id !== undefined) d.root.setAttribute('data-attachment-id', String(item.id));
    } else {
      var errText = item.error || 'Upload failed.';
      if (window.ZivoAuth && typeof window.ZivoAuth.setLinkedText === 'function') {
        try { window.ZivoAuth.setLinkedText(d.meta, errText, window.ZivoAuth.signInUrl()); }
        catch (e) { d.meta.textContent = errText; }
      } else {
        d.meta.textContent = errText;
      }
      d.root.title = errText;
      if (d.review) d.review.hidden = true;
      d.retry.hidden = !item.retryable;
      d.retry.setAttribute('aria-label', 'Retry upload of ' + item.name);
      d.root.removeAttribute('data-attachment-id');
    }
  }

  function waitAbortable(ms, signal) {
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(resolve, ms);
      if (!signal) return;
      if (signal.aborted) {
        clearTimeout(timer);
        var e0 = new Error('Aborted');
        e0.name = 'AbortError';
        reject(e0);
        return;
      }
      signal.addEventListener('abort', function () {
        clearTimeout(timer);
        var err = new Error('Aborted');
        err.name = 'AbortError';
        reject(err);
      }, { once: true });
    });
  }

  async function pollEtaUploadJob(item, initial, signal) {
    var jobId = String(initial.job_id || '');
    if (!jobId) throw new Error('The server did not return an upload job id.');
    if (item.timeoutId) { clearTimeout(item.timeoutId); item.timeoutId = 0; }
    item.kind = initial.kind || 'document';
    item.jobId = jobId;
    item.jobStatus = 'queued';
    item.jobProgress = 5;
    updateChip(item);
    emitChange();
    var delay = 700;
    var deadline = Date.now() + Math.max(config.uploadTimeoutMs || 0, 30 * 60 * 1000);
    try {
      while (true) {
        if (Date.now() > deadline) throw new Error('Upload is taking too long. Check Sources in a minute.');
        await waitAbortable(delay, signal);
        delay = Math.min(5000, Math.round(delay * 1.5));
        var res = await fetch('/api/eta/jobs/' + encodeURIComponent(jobId), { method: 'GET', cache: 'no-store', signal: signal });
        var d = await res.json().catch(function () { return {}; });
        if (!res.ok || !d || d.ok === false) {
          throw new Error(String((d && d.error) || ('Could not check the upload job (HTTP ' + res.status + ').')).slice(0, 400));
        }
        var job = d.job || {};
        var st = String(job.status || '');
        item.jobStatus = st;
        item.jobProgress = st === 'running' ? 50 : 10;
        updateChip(item);
        if (st === 'succeeded') {
          var result = job.result || {};
          var response = (result && result.response && typeof result.response === 'object') ? result.response : result;
          if (result.ok === false || response.ok === false) {
            throw new Error(String(response.error || job.error || 'Upload failed.').slice(0, 400));
          }
          if (response.id === undefined || response.id === null || response.id === '') {
            if (response.document_id) response.id = response.document_id;
            else throw new Error('Upload finished without a saved source record.');
          }
          return response;
        }
        if (st === 'failed') throw new Error(String(job.error || 'Upload failed.').slice(0, 400));
        if (st === 'cancelled') throw new Error('Upload was cancelled.');
      }
    } catch (err) {
      throw err;
    }
  }

  async function pollAudioJob(item, initial, signal, controller) {
    var jobId = String(initial.job_id || initial.id || '');
    if (!jobId) throw new Error('The server did not return an audio job id.');
    if (item.timeoutId) { clearTimeout(item.timeoutId); item.timeoutId = 0; }
    item.kind = initial.kind || 'audio';
    item.jobId = jobId;
    item.jobStatus = 'queued';
    updateChip(item);
    emitChange();
    var delay = 700;
    var deadline = Date.now() + Math.max(config.uploadTimeoutMs || 0, 30 * 60 * 1000);
    try {
      while (true) {
        if (Date.now() > deadline) throw new Error('Audio transcription is taking too long. Check Sources in a minute.');
        await waitAbortable(delay, signal);
        delay = Math.min(5000, Math.round(delay * 1.5));
        var res = await fetch('/api/ingest/jobs/' + encodeURIComponent(jobId), { method: 'GET', cache: 'no-store', signal: signal });
        var d = await res.json().catch(function () { return {}; });
        if (!res.ok || !d || d.ok === false) {
          throw new Error(String((d && d.error) || ('Could not check the transcription job (HTTP ' + res.status + ').')).slice(0, 400));
        }
        var job = d.job || d;
        var st = String(job.status || '');
        item.jobStatus = st;
        item.jobProgress = Math.max(0, Math.min(100, Number(job.progress || 0)));
        updateChip(item);
        if (st === 'ready' || (st !== 'failed' && st !== 'cancelled' && st !== 'running' && st !== 'queued' && st !== 'pending' && job.document_id)) {
          var r = job.result || {};
          var doc = job.document || r.document || {};
          var docId = job.document_id || r.document_id || doc.id || null;
          if (!docId) throw new Error('Transcription finished without a document.');
          return {
            ok: true, id: docId, document_id: docId, job_id: jobId, status: 'ready',
            filename: doc.filename || job.filename || item.name,
            format: doc.format || 'txt', chars: (typeof doc.chars === 'number' ? doc.chars : null),
            pages: doc.pages, ocr_confidence: null, preview: doc.preview || '',
            deduped: !!r.deduped, durable: true
          };
        }
        if (st === 'failed') throw new Error(String(job.error || 'Audio transcription failed.').slice(0, 400));
        if (st === 'cancelled') throw new Error('Audio transcription was cancelled.');
      }
    } catch (err) {
      if (err && err.name === 'AbortError' && jobId) {
        try { fetch('/api/ingest/jobs/' + encodeURIComponent(jobId) + '/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', keepalive: true }).catch(function () {}); } catch (e) {}
      }
      throw err;
    }
  }

  function startUpload(item) {
    if (items.indexOf(item) === -1) return Promise.resolve();
    if (item.timeoutId) { clearTimeout(item.timeoutId); item.timeoutId = 0; }
    item.status = 'uploading';
    item.id = null;
    item.documentId = null;
    item.format = '';
    item.pages = null;
    item.ocrConfidence = null;
    item.deduped = false;
    item.durable = false;
    item.lowOcr = false;
    item.chars = null;
    item.preview = '';
    item.error = '';
    item.retryable = false;
    item.jobId = null;
    item.jobStatus = '';
    item.jobProgress = 0;
    var controller = (typeof AbortController === 'function') ? new AbortController() : null;
    item.controller = controller;
    var timedOut = false;
    updateChip(item);
    emitChange();

    return (async function () {
      try {
        if (items.indexOf(item) === -1) return;

        // Raw binary upload: streams the file straight from disk (no base64 or JSON
        // copies), so files up to the 1 GB limit do not blow up browser memory.
        var mime = guessMime(item.file);
        var sep = config.uploadUrl.indexOf('?') === -1 ? '?' : '&';
        var rawUrl = config.uploadUrl + sep + 'filename=' + encodeURIComponent(item.name) + '&mime=' + encodeURIComponent(mime);
        var request = {
          method: 'POST',
          headers: { 'Content-Type': mime || 'application/octet-stream' },
          body: item.file
        };
        if (controller) request.signal = controller.signal;
        if (config.uploadTimeoutMs > 0) {
          item.timeoutId = setTimeout(function () {
            timedOut = true;
            if (controller) { try { controller.abort(); } catch (e) {} }
          }, config.uploadTimeoutMs);
        }

        var res = await fetch(rawUrl, request);
        var raw = '';
        try { raw = await res.text(); } catch (e) { raw = ''; }
        var json = null;
        if (raw) { try { json = JSON.parse(raw); } catch (e) { json = null; } }

        if (!res.ok) {
          if (res.status === 401 && json && json.guest_limit && typeof window.zivoOnGuestLimit === 'function') {
            try { window.zivoOnGuestLimit(json); } catch (e) {}
          }
          var serverMessage = json && (json.error || json.message);
          var fallback = res.status === 413 ? 'That file is too large for the server.' : ('Upload failed (HTTP ' + res.status + ').');
          throw new Error(String(serverMessage || fallback).slice(0, 400));
        }
        if (json.ok !== true) throw new Error(String(json.error || json.message || 'Upload failed.').slice(0, 400));
        if (items.indexOf(item) === -1) return;
        if (json.kind === 'document' && json.job_id) {
          json = await pollEtaUploadJob(item, json, controller ? controller.signal : null);
          if (items.indexOf(item) === -1) return;
        } else if (json.job_id && json.status !== 'ready') {
          json = await pollAudioJob(item, json, controller ? controller.signal : null, controller);
          if (items.indexOf(item) === -1) return;
        }
        if (json.id === undefined || json.id === null || json.id === '') throw new Error('The server did not return an attachment id.');
        if (timedOut) throw new Error('Upload timed out. Try again.');

        item.id = json.id;
        item.documentId = (json.document_id !== undefined && json.document_id !== null) ? json.document_id : null;
        item.format = typeof json.format === 'string' ? json.format : '';
        item.pages = (typeof json.pages === 'number' && isFinite(json.pages)) ? json.pages : null;
        item.ocrConfidence = (typeof json.ocr_confidence === 'number' && isFinite(json.ocr_confidence)) ? json.ocr_confidence : null;
        item.deduped = json.deduped === true;
        item.durable = json.durable === true;
        item.lowOcr = item.ocrConfidence !== null && item.ocrConfidence < 70;
        item.chars = (typeof json.chars === 'number' && isFinite(json.chars)) ? json.chars : null;
        item.preview = typeof json.preview === 'string' ? json.preview : '';
        item.status = 'ready';
      } catch (err) {
        if (items.indexOf(item) === -1) return;
        item.status = 'error';
        item.error = uploadErrorMessage(err, timedOut);
        item.retryable = true;
        reportError(item.error, item);
      } finally {
        if (item.timeoutId) { clearTimeout(item.timeoutId); item.timeoutId = 0; }
        item.controller = null;
        if (items.indexOf(item) !== -1) {
          updateChip(item);
          emitChange();
          if (item.status === 'ready') {
            announce(item.name + ' is ready to send.' + (item.chars > 0 ? ' ' + formatCount(item.chars) + ' characters.' : ''));
          } else if (item.status === 'error') {
            announce('Could not upload ' + item.name + '. ' + item.error);
          }
        }
      }
    })();
  }

  function addFiles(fileInput) {
    if (!initialized) return Promise.resolve([]);
    var files = toFileArray(fileInput);
    if (!files.length) return Promise.resolve([]);

    var room = config.maxFiles - items.length;
    if (room <= 0) {
      showNotice('You can attach up to ' + config.maxFiles + ' files at a time. Remove one to add another.');
      return Promise.resolve([]);
    }
    var skipped = 0;
    if (files.length > room) {
      skipped = files.length - room;
      files = files.slice(0, room);
      showNotice('Up to ' + config.maxFiles + ' attachments at once. ' + skipped + ' file' + (skipped === 1 ? ' was' : 's were') + ' skipped.');
    }

    var uploadedCount = 0;
    var rejectedCount = 0;
    var newItems = [];
    for (var i = 0; i < files.length; i++) {
      var item = newItem(files[i]);
      var problem = validationError(files[i]);
      if (problem) {
        item.status = 'error';
        item.error = problem;
        item.retryable = false;
        rejectedCount += 1;
      } else {
        item.status = 'uploading';
        uploadedCount += 1;
      }
      items.push(item);
      newItems.push(item);
      appendChip(item);
      if (problem) reportError(problem, item);
    }

    var uploads = [];
    for (var j = 0; j < newItems.length; j++) {
      if (newItems[j].status === 'uploading') uploads.push(startUpload(newItems[j]));
    }

    updateTrayVisibility();
    emitChange();
    if (uploadedCount > 0) announce('Uploading ' + uploadedCount + ' file' + (uploadedCount === 1 ? '…' : 's…'));
    if (rejectedCount > 0) announce('Could not add ' + rejectedCount + ' file' + (rejectedCount === 1 ? '.' : 's.'));
    return Promise.all(uploads);
  }

  function removeItem(item) {
    var idx = items.indexOf(item);
    if (idx === -1) return false;
    var name = item.name;
    items.splice(idx, 1);
    if (item.controller) { try { item.controller.abort(); } catch (e) {} item.controller = null; }
    if (item.timeoutId) { clearTimeout(item.timeoutId); item.timeoutId = 0; }
    if (item.dom && item.dom.root && item.dom.root.parentNode) item.dom.root.parentNode.removeChild(item.dom.root);
    item.dom = null;
    updateTrayVisibility();
    emitChange();
    announce('Removed ' + name + '.');
    return true;
  }

  function removeAttachment(uid) {
    for (var i = 0; i < items.length; i++) {
      if (items[i].uid === uid) return removeItem(items[i]);
    }
    return false;
  }

  function retryAttachment(uid) {
    for (var i = 0; i < items.length; i++) {
      if (items[i].uid === uid) { retryItem(items[i]); return true; }
    }
    return false;
  }

  function consumeAttachmentIds() {
    var ready = [];
    for (var i = 0; i < items.length; i++) {
      if (items[i].status === 'ready') ready.push(items[i]);
    }
    if (!ready.length) return [];
    var ids = [];
    for (var j = 0; j < ready.length; j++) {
      var id = ready[j].id;
      if (id !== null && id !== undefined && id !== '' && ids.indexOf(id) === -1) ids.push(id);
    }
    items = items.filter(function (it) { return it.status !== 'ready'; });
    for (var k = 0; k < ready.length; k++) {
      var d = ready[k].dom;
      if (d && d.root && d.root.parentNode) d.root.parentNode.removeChild(d.root);
      ready[k].dom = null;
    }
    updateTrayVisibility();
    emitChange();
    return ids;
  }

  function clearAttachments() {
    var old = items;
    items = [];
    for (var i = 0; i < old.length; i++) {
      var it = old[i];
      if (it.controller) { try { it.controller.abort(); } catch (e) {} it.controller = null; }
      if (it.timeoutId) { clearTimeout(it.timeoutId); it.timeoutId = 0; }
      if (it.dom && it.dom.root && it.dom.root.parentNode) it.dom.root.parentNode.removeChild(it.dom.root);
      it.dom = null;
    }
    if (els.input) { try { els.input.value = ''; } catch (e) {} }
    hideNotice();
    updateTrayVisibility();
    if (initialized) emitChange();
    if (old.length) announce('Attachments cleared.');
  }

  function openPicker() {
    try {
      if (els.input && !els.input.disabled) els.input.click();
    } catch (e) {}
  }

  function plusIcon() {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '20');
    svg.setAttribute('height', '20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    var path = document.createElementNS(ns, 'path');
    path.setAttribute('d', 'M12 5v14M5 12h14');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', 'currentColor');
    path.setAttribute('stroke-width', '2');
    path.setAttribute('stroke-linecap', 'round');
    svg.appendChild(path);
    return svg;
  }

  function initUploadUI(options) {
    options = options || {};
    var composer = options.composerEl;
    if (typeof composer === 'string') composer = document.querySelector(composer);
    if (!composer) composer = document.querySelector('.composer');
    if (!composer || composer.nodeType !== 1) {
      if (window.console && console.error) console.error('[ZivoUpload] initUploadUI: composer element not found. Pass { composerEl: document.querySelector(".composer") }.');
      return api;
    }
    if (initialized) {
      if (els.composer === composer) return api;
      destroyUploadUI();
    }

    config = normalizeConfig(options);

    var tray = document.createElement('div');
    tray.className = 'zivo-upload-tray';
    tray.hidden = true;
    tray.setAttribute('data-zivo-upload-tray', '');
    var notice = document.createElement('p');
    notice.className = 'zivo-upload-notice';
    notice.setAttribute('role', 'status');
    notice.hidden = true;
    var list = document.createElement('ul');
    list.className = 'zivo-upload-list';
    list.setAttribute('aria-label', 'Attachments');
    tray.appendChild(notice);
    tray.appendChild(list);
    if (composer.parentNode) composer.parentNode.insertBefore(tray, composer);
    else composer.appendChild(tray);

    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'zivo-upload-btn';
    button.setAttribute('data-zivo-upload-btn', '');
    button.setAttribute('aria-label', 'Attach a file');
    button.title = 'Attach a file: PDF, DOCX, TXT, MD, CSV, TSV, JSON, HTML, or image';
    button.appendChild(plusIcon());
    composer.insertBefore(button, composer.firstChild);
    composer.classList.add('zivo-has-upload');

    var input = options.fileInputEl || null;
    ownsInput = !input;
    if (!input) {
      input = document.createElement('input');
      input.type = 'file';
      input.className = 'zivo-upload-input';
      input.setAttribute('data-zivo-upload-input', '');
      input.setAttribute('aria-hidden', 'true');
      input.setAttribute('tabindex', '-1');
      composer.appendChild(input);
    } else {
      if (input.tagName === 'INPUT' && input.type !== 'file') input.type = 'file';
      input.classList.add('zivo-upload-input');
      input.setAttribute('data-zivo-upload-input', '');
      if (!input.multiple) input.multiple = true;
      if (!input.getAttribute('accept')) input.setAttribute('accept', config.accept);
    }
    if (ownsInput) {
      input.multiple = true;
      input.setAttribute('accept', config.accept);
    }

    var live = document.createElement('span');
    live.className = 'zivo-upload-sr';
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');
    live.setAttribute('aria-atomic', 'true');
    composer.appendChild(live);

    els.composer = composer;
    els.button = button;
    els.input = input;
    els.tray = tray;
    els.list = list;
    els.notice = notice;
    els.live = live;

    bind(button, 'click', function (event) {
      if (event && event.preventDefault) event.preventDefault();
      if (input.disabled) return;
      /* Let the learning layer open the unified composer menu. Without a
         handler (or if it declines), keep the original attach behavior. */
      var handled = false;
      try {
        var plusEv = new CustomEvent('zivo-upload-plus', {
          bubbles: true, cancelable: true, detail: { button: button }
        });
        button.dispatchEvent(plusEv);
        handled = !!plusEv.defaultPrevented;
      } catch (e) {}
      if (!handled) openPicker();
    });
    // Keep focus (+ mobile keyboard) in the textarea while opening the picker.
    bind(button, 'mousedown', function (event) { if (event && event.preventDefault) event.preventDefault(); });
    bind(input, 'change', function () {
      var picked = [];
      if (input.files) for (var i = 0; i < input.files.length; i++) picked.push(input.files[i]);
      try { input.value = ''; } catch (err) {}
      if (picked.length) addFiles(picked);
    });

    if (config.dragAndDrop) {
      var hasFiles = function (event) {
        var dt = event && event.dataTransfer;
        if (!dt || !dt.types) return false;
        for (var i = 0; i < dt.types.length; i++) if (dt.types[i] === 'Files') return true;
        return false;
      };
      var onDragEnter = function (event) {
        if (!hasFiles(event)) return;
        event.preventDefault();
        dragDepth += 1;
        if (els.composer) els.composer.classList.add('zivo-upload-dragover');
      };
      var onDragOver = function (event) {
        if (!hasFiles(event)) return;
        event.preventDefault();
        if (event.dataTransfer) { try { event.dataTransfer.dropEffect = 'copy'; } catch (e) {} }
      };
      var onDragLeave = function () {
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0 && els.composer) els.composer.classList.remove('zivo-upload-dragover');
      };
      var onDrop = function (event) {
        if (!hasFiles(event)) return;
        event.preventDefault();
        dragDepth = 0;
        if (els.composer) els.composer.classList.remove('zivo-upload-dragover');
        var dropped = event.dataTransfer && event.dataTransfer.files;
        if (dropped && dropped.length) addFiles(dropped);
      };
      var resetDrag = function () {
        dragDepth = 0;
        if (els.composer) els.composer.classList.remove('zivo-upload-dragover');
      };
      [composer, tray].forEach(function (zone) {
        bind(zone, 'dragenter', onDragEnter);
        bind(zone, 'dragover', onDragOver);
        bind(zone, 'dragleave', onDragLeave);
        bind(zone, 'drop', onDrop);
      });
      bind(window, 'dragend', resetDrag);
      bind(window, 'blur', resetDrag);
    }

    initialized = true;
    emitChange();
    return api;
  }

  function destroyUploadUI() {
    if (!initialized) return;
    clearAttachments();
    for (var i = 0; i < listeners.length; i++) { try { listeners[i](); } catch (e) {} }
    listeners = [];
    dragDepth = 0;
    if (els.composer) els.composer.classList.remove('zivo-has-upload', 'zivo-upload-dragover');
    if (els.button && els.button.parentNode) els.button.parentNode.removeChild(els.button);
    if (els.tray && els.tray.parentNode) els.tray.parentNode.removeChild(els.tray);
    if (els.live && els.live.parentNode) els.live.parentNode.removeChild(els.live);
    if (ownsInput && els.input && els.input.parentNode) els.input.parentNode.removeChild(els.input);
    if (!ownsInput && els.input) els.input.classList.remove('zivo-upload-input');
    els = { composer: null, button: null, input: null, tray: null, list: null, notice: null, live: null };
    initialized = false;
    ownsInput = false;
    items = [];
    seq = 0;
  }

  var api = {
    version: VERSION,
    initUploadUI: initUploadUI,
    destroyUploadUI: destroyUploadUI,
    consumeAttachmentIds: consumeAttachmentIds,
    peekAttachmentIds: peekAttachmentIds,
    getAttachmentIds: peekAttachmentIds,
    clearAttachments: clearAttachments,
    removeAttachment: removeAttachment,
    retryAttachment: retryAttachment,
    addFiles: addFiles,
    openFilePicker: openPicker,
    hasReadyAttachments: hasReadyAttachments,
    isUploading: isUploading,
    hasAttachments: hasAttachments,
    getState: getState,
    getElements: getElements
  };

  window.ZivoUpload = api;
  try { window.dispatchEvent(new Event('zivo-vendor-ready')); } catch (e) {}
})();
