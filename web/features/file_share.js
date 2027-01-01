/* Zivo anonymous File share: uploader and recipient pages.
   Vanilla JS. All user filenames render through textContent; no model or file
   content is ever inserted as HTML. Uses XHR for upload progress. */
(function () {
  'use strict';
  var root = document.body;
  if (!root) return;
  var mode = root.getAttribute('data-zivo-file-share');
  if (mode === 'upload') {
    bootUploader();
  } else if (mode === 'view') {
    bootViewer();
  }

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function fmtBytes(bytes) {
    var n = Number(bytes) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n < 10240 ? (n / 1024).toFixed(1) : (n / 1024).toFixed(0)) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n < 10 * 1024 * 1024 ? (n / (1024 * 1024)).toFixed(1) : (n / (1024 * 1024)).toFixed(0)) + ' MB';
    return (n / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
  }

  function fileIcon() {
    var box = el('span', 'fs-file-ico');
    box.setAttribute('aria-hidden', 'true');
    box.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 4.5h8l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V6a1.5 1.5 0 0 1 1-1.5Z"/><path d="M14 4.5V9h4"/></svg>';
    return box;
  }

  function formatLeft(ms) {
    var left = Math.max(0, Math.round(ms / 1000));
    var h = Math.floor(left / 3600);
    var m = Math.floor((left % 3600) / 60);
    var s = left % 60;
    var parts = [];
    if (h) parts.push(h + 'h');
    if (h || m) parts.push(m + 'm');
    parts.push((s < 10 ? '0' : '') + s + 's');
    return { left: left, text: parts.join(' ') };
  }

  function localTime(ms) {
    try {
      return new Date(ms).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
    } catch (e) {
      return '';
    }
  }

  /* ── Recipient page ─────────────────────────────────────────────── */
  function bootViewer() {
    var countdownEl = $('fsCountdown');
    var expiryEl = $('fsExpiryText');
    var noticeEl = $('fsViewNotice');
    var expiresRaw = root.getAttribute('data-expires-at') || '';
    var expiresMs = Number(expiresRaw);
    if (!countdownEl || !expiresMs || isNaN(expiresMs)) return;
    var timer = 0;

    function markExpired() {
      if (timer) { clearInterval(timer); timer = 0; }
      countdownEl.textContent = 'expired';
      if (expiryEl) expiryEl.textContent = 'This link has expired. Its files were deleted automatically after 2 hours.';
      if (noticeEl) noticeEl.hidden = false;
      var links = document.querySelectorAll('.fs-download-btn');
      Array.prototype.forEach.call(links, function (a) {
        a.removeAttribute('href');
        a.removeAttribute('download');
        a.setAttribute('aria-disabled', 'true');
        a.setAttribute('tabindex', '-1');
      });
      var rows = document.querySelectorAll('.fs-download-item');
      Array.prototype.forEach.call(rows, function (row) {
        row.classList.add('is-expired');
      });
    }

    function tick() {
      var ms = expiresMs - Date.now();
      if (ms <= 0) { markExpired(); return; }
      countdownEl.textContent = formatLeft(ms).text;
      if (expiryEl) {
        var at = localTime(expiresMs);
        expiryEl.textContent = 'Link expires at ' + at + '. Files are deleted automatically after 2 hours.';
      }
    }

    tick();
    if (expiresMs - Date.now() > 0) timer = setInterval(tick, 1000);
  }

  /* ── Uploader page ──────────────────────────────────────────────── */
  function bootUploader() {
    var maxBytes = Number(root.getAttribute('data-max-total-bytes')) || (1024 * 1024 * 1024);
    var drop = $('fsDrop');
    var input = $('fsFileInput');
    var listWrap = $('fsListWrap');
    var fileList = $('fsFileList');
    var countEl = $('fsCount');
    var sizeEl = $('fsSize');
    var meterFill = $('fsMeterFill');
    var messageEl = $('fsMessage');
    var uploadCard = $('fsUploadCard');
    var shareBtn = $('fsShareBtn');
    var clearBtn = $('fsClearBtn');
    var progressCard = $('fsProgressCard');
    var progressText = $('fsProgressText');
    var progressFill = $('fsProgressFill');
    var progressBar = progressCard ? progressCard.querySelector('.fs-progress') : null;
    var progressList = $('fsProgressList');
    var retryBtn = $('fsRetryBtn');
    var doneCard = $('fsDoneCard');
    var linkInput = $('fsLinkInput');
    var copyBtn = $('fsCopyBtn');
    var expiryEl = $('fsExpiry');
    var doneFiles = $('fsDoneFiles');
    var copyStatus = $('fsCopyStatus');
    var openLink = $('fsOpenLink');
    var newBtn = $('fsNewBtn');
    if (!drop || !input || !fileList || !shareBtn) return;

    var nextId = 1;
    var files = [];
    var share = null;
    var busy = false;
    var timer = 0;
    var copyTimer = 0;
    var progressRows = {};

    function totalBytes() {
      return files.reduce(function (sum, item) { return sum + (Number(item.file.size) || 0); }, 0);
    }

    function showMessage(text, kind) {
      if (!messageEl) return;
      messageEl.textContent = text || '';
      messageEl.className = 'fs-message' + (kind ? ' ' + kind : '');
      messageEl.hidden = !text;
    }

    function updateControls() {
      var total = totalBytes();
      var over = total > maxBytes;
      shareBtn.disabled = busy || !files.length || over;
      if (clearBtn) clearBtn.disabled = busy || !files.length;
      if (shareBtn) {
        var nextLabel = busy ? 'Uploading...' : (share && files.some(function (f) { return f.status === 'error'; }) ? 'Retry upload' : 'Create share link');
        var label = shareBtn.querySelector('span');
        if (!label) {
          shareBtn.textContent = '';
          label = document.createElement('span');
          shareBtn.appendChild(label);
        }
        label.textContent = nextLabel;
      }
      if (retryBtn) retryBtn.disabled = busy;
    }

    function renderSelected() {
      if (!fileList) return;
      fileList.textContent = '';
      var total = totalBytes();
      files.forEach(function (item) {
        var li = el('li', 'fs-list-item');
        li.appendChild(fileIcon());
        var main = el('span', 'fs-file-main');
        main.appendChild(el('span', 'fs-file-name', item.file.name || 'file'));
        main.appendChild(el('span', 'fs-file-meta', fmtBytes(item.file.size)));
        li.appendChild(main);
        var rm = el('button', 'fs-remove-btn', '\u00d7');
        rm.type = 'button';
        rm.setAttribute('aria-label', 'Remove ' + (item.file.name || 'file'));
        rm.title = 'Remove';
        rm.disabled = busy;
        rm.addEventListener('click', function () {
          if (busy) return;
          files = files.filter(function (x) { return x.id !== item.id; });
          renderSelected();
          updateControls();
          if (!files.length) showMessage('');
        });
        li.appendChild(rm);
        fileList.appendChild(li);
      });
      if (listWrap) listWrap.hidden = !files.length;
      if (countEl) countEl.textContent = files.length + (files.length === 1 ? ' file' : ' files');
      if (sizeEl) sizeEl.textContent = fmtBytes(total) + ' of ' + fmtBytes(maxBytes);
      if (meterFill) {
        var pct = maxBytes > 0 ? Math.min(100, (total / maxBytes) * 100) : 0;
        meterFill.style.width = pct + '%';
        meterFill.classList.toggle('is-near', total <= maxBytes && pct >= 80);
        meterFill.classList.toggle('is-over', total > maxBytes);
      }
    }

    function addFiles(list) {
      if (busy) return;
      var incoming = [];
      for (var i = 0; i < (list ? list.length : 0); i++) {
        var f = list[i];
        if (!f || typeof f.name !== 'string' || typeof f.size !== 'number') continue;
        incoming.push({ id: nextId++, file: f, status: 'waiting', progress: 0, loaded: 0, response: null });
      }
      if (!incoming.length) return;
      var current = totalBytes();
      var addBytes = incoming.reduce(function (sum, item) { return sum + (Number(item.file.size) || 0); }, 0);
      if (current + addBytes > maxBytes) {
        showMessage('These files would go over the 1 GB total limit. Selected: ' + fmtBytes(current) +
          '. Added: ' + fmtBytes(addBytes) + '. Remove a file or choose smaller ones.', 'is-error');
        return;
      }
      showMessage('');
      files = files.concat(incoming);
      renderSelected();
      updateControls();
    }

    function rowStateClass(item) {
      if (item.status === 'done') return 'is-done';
      if (item.status === 'processing') return 'is-processing';
      if (item.status === 'uploading') return 'is-uploading';
      if (item.status === 'error') return 'is-error';
      return 'is-waiting';
    }

    function renderProgressList(pendingIndex, currentName, currentPct) {
      if (!progressList) return;
      progressList.textContent = '';
      progressRows = {};
      files.forEach(function (item) {
        var li = el('li', 'fs-list-item fs-progress-item');
        li.classList.add(rowStateClass(item));
        li.appendChild(fileIcon());
        var main = el('span', 'fs-file-main');
        main.appendChild(el('span', 'fs-file-name', item.file.name || 'file'));
        main.appendChild(el('span', 'fs-file-meta', fmtBytes(item.file.size)));
        li.appendChild(main);
        var st = el('span', 'fs-progress-status');
        st.textContent = statusText(item);
        li.appendChild(st);
        progressList.appendChild(li);
        progressRows[item.id] = { li: li, statusEl: st };
      });
      updateProgressBar(pendingIndex, currentName, currentPct);
    }

    function statusText(item) {
      if (item.status === 'done') return 'Uploaded';
      if (item.status === 'processing') return 'Saving...';
      if (item.status === 'error') return 'Failed';
      if (item.status === 'uploading') return Math.round((item.progress || 0) * 100) + '%';
      return 'Waiting';
    }

    function updateRow(item) {
      var row = progressRows[item.id];
      if (!row) return;
      row.li.classList.remove('is-waiting', 'is-uploading', 'is-processing', 'is-done', 'is-error');
      row.li.classList.add(rowStateClass(item));
      row.statusEl.textContent = statusText(item);
    }

    function updateProgressBar(pendingIndex, currentName, currentPct) {
      var total = Math.max(1, totalBytes());
      var doneBytes = files.reduce(function (sum, item) {
        if (item.status === 'done' || item.status === 'processing') return sum + (Number(item.file.size) || 0);
        if (item.status === 'uploading') return sum + Math.max(0, Math.min(Number(item.file.size) || 0, item.loaded || 0));
        return sum;
      }, 0);
      var pct = Math.max(0, Math.min(100, (doneBytes / total) * 100));
      if (progressFill) progressFill.style.width = pct + '%';
      if (progressBar) progressBar.setAttribute('aria-valuenow', String(Math.round(pct)));
      if (progressText) {
        if (currentName && currentPct !== undefined && currentPct !== null) {
          var shownPct = Math.max(0, Math.min(1, Number(currentPct) || 0));
          progressText.textContent = 'Uploading ' + (pendingIndex + 1) + ' of ' + pendingCountCache + ': ' + currentName +
            ' (' + Math.round(shownPct * 100) + '%). ' + fmtBytes(doneBytes) + ' of ' + fmtBytes(total);
        } else {
          progressText.textContent = 'Preparing upload...';
        }
      }
    }

    var pendingCountCache = 1;

    function resetAll() {
      if (busy) return;
      if (timer) { clearInterval(timer); timer = 0; }
      files = [];
      share = null;
      progressRows = {};
      if (input) input.value = '';
      if (listWrap) listWrap.hidden = true;
      if (progressCard) progressCard.hidden = true;
      if (doneCard) doneCard.hidden = true;
      if (uploadCard) uploadCard.hidden = false;
      if (copyStatus) copyStatus.hidden = true;
      showMessage('');
      renderSelected();
      updateControls();
    }

    function createShareRequest() {
      return fetch('/api/public/file-share', {
        method: 'POST',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      }).then(function (res) {
        return res.text().then(function (text) {
          var data = {};
          try { data = JSON.parse(text || '{}'); } catch (e) { data = {}; }
          if (!res.ok || !data || data.ok === false) {
            throw new Error((data && data.error) ? String(data.error) : 'Could not create a share link right now.');
          }
          if (!data.share || !data.share.token) throw new Error('Could not create a share link right now.');
          return data.share;
        });
      }).catch(function (err) {
        if (err && err.message) throw err;
        throw new Error('Could not reach the server. Check your connection and try again.');
      });
    }

    function pollUploadJob(token, jobId, onProcessing) {
      return new Promise(function (resolve, reject) {
        var started = Date.now();
        var failures = 0;
        function step() {
          if (Date.now() - started > 20 * 60 * 1000) {
            reject(new Error('Saving that file is taking too long. Please try again.'));
            return;
          }
          fetch('/api/public/file-share/' + encodeURIComponent(token) + '/uploads/' + encodeURIComponent(jobId), {
            credentials: 'same-origin',
            cache: 'no-store'
          }).then(function (res) {
            return res.text().then(function (text) {
              var data = {};
              try { data = JSON.parse(text || '{}'); } catch (e) { data = {}; }
              return { status: res.status, data: data || {} };
            });
          }).then(function (out) {
            var data = out.data || {};
            if (out.status === 202 || data.status === 'queued' || data.status === 'running') {
              failures = 0;
              if (onProcessing) onProcessing(data.status || 'queued');
              setTimeout(step, 700);
              return;
            }
            if (data.ok && data.status === 'succeeded') {
              resolve(data);
              return;
            }
            if (data.ok === false) {
              reject(new Error(data.error ? String(data.error) : 'Upload failed.'));
              return;
            }
            if (out.status === 404) {
              reject(new Error(data.error ? String(data.error) : 'Upload was not found.'));
              return;
            }
            failures = (failures || 0) + 1;
            if (failures >= 5) {
              reject(new Error(data.error ? String(data.error) : 'Could not check the upload status.'));
              return;
            }
            setTimeout(step, 1000);
          }).catch(function () {
            failures = (failures || 0) + 1;
            if (failures >= 5) {
              reject(new Error('Could not reach the server while saving the upload. Check your connection and try again.'));
              return;
            }
            setTimeout(step, 1000);
          });
        }
        step();
      });
    }

    function uploadFileRequest(token, file, onProgress, onProcessing) {
      return new Promise(function (resolve, reject) {
        var xhr = new XMLHttpRequest();
        var url = '/api/public/file-share/' + encodeURIComponent(token) + '/files?filename=' +
          encodeURIComponent(file.name || 'file') + '&mime=' + encodeURIComponent(file.type || '');
        xhr.open('POST', url, true);
        xhr.withCredentials = true;
        xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream');
        xhr.upload.onprogress = function (ev) {
          if (ev && ev.lengthComputable) onProgress(ev.loaded, ev.total);
        };
        xhr.onload = function () {
          var data = {};
          try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) { data = {}; }
          if (xhr.status >= 200 && xhr.status < 300 && data && data.ok !== false) {
            if (data.job_id && data.status !== 'succeeded') {
              if (onProcessing) onProcessing(data.status || 'queued');
              pollUploadJob(token, data.job_id, onProcessing).then(resolve, reject);
            } else {
              resolve(data);
            }
          } else {
            var msg = (data && data.error) ? String(data.error) : 'Upload failed (' + xhr.status + ').';
            reject(new Error(msg));
          }
        };
        xhr.onerror = function () {
          reject(new Error('Could not reach the server while uploading. Check your connection and try again.'));
        };
        xhr.onabort = function () { reject(new Error('Upload was cancelled.')); };
        xhr.send(file);
      });
    }

    function uploadPending(pending) {
      var index = 0;
      function next() {
        if (index >= pending.length) return Promise.resolve();
        var item = pending[index];
        var pos = index;
        index += 1;
        item.status = 'uploading';
        item.loaded = 0;
        item.progress = 0;
        item.error = '';
        updateRow(item);
        updateProgressBar(pos, item.file.name, 0);
        return uploadFileRequest(share.token, item.file, function (loaded, totalSize) {
          item.loaded = loaded;
          item.progress = totalSize > 0 ? loaded / totalSize : 1;
          updateRow(item);
          updateProgressBar(pos, item.file.name, item.progress);
        }, function () {
          item.status = 'processing';
          item.loaded = Number(item.file.size) || 0;
          item.progress = 1;
          updateRow(item);
          updateProgressBar(pos, item.file.name, 1);
          if (progressText) progressText.textContent = 'Saving ' + (item.file.name || 'file') + ' on the server...';
        }).then(function (data) {
          item.status = 'done';
          item.loaded = Number(item.file.size) || 0;
          item.progress = 1;
          item.response = data && data.file ? data.file : null;
          if (data && data.expires_at_ms) share.expires_at_ms = Number(data.expires_at_ms);
          updateRow(item);
          updateProgressBar(pos, '', null);
          return next();
        }, function (err) {
          item.status = 'error';
          item.loaded = 0;
          updateRow(item);
          throw err;
        });
      }
      return next();
    }

    function showDone() {
      if (timer) { clearInterval(timer); timer = 0; }
      if (uploadCard) uploadCard.hidden = true;
      if (progressCard) progressCard.hidden = true;
      if (doneCard) doneCard.hidden = false;
      var link = window.location.origin + '/file-share/' + share.token;
      if (linkInput) linkInput.value = link;
      if (openLink) openLink.setAttribute('href', '/file-share/' + share.token);
      if (doneFiles) {
        doneFiles.textContent = '';
        files.forEach(function (item) {
          if (item.status !== 'done') return;
          var row = el('div', 'fs-file-row');
          row.appendChild(el('span', '', item.file.name || 'file'));
          row.appendChild(el('span', '', fmtBytes(item.file.size)));
          doneFiles.appendChild(row);
        });
      }
      var expiresMs = Number(share.expires_at_ms) || (Date.now() + 2 * 60 * 60 * 1000);
      function tick() {
        var ms = expiresMs - Date.now();
        if (ms <= 0) {
          if (expiryEl) expiryEl.textContent = 'This link has expired. Its files were deleted automatically after 2 hours.';
          if (copyBtn) copyBtn.disabled = true;
          if (timer) { clearInterval(timer); timer = 0; }
          return;
        }
        if (expiryEl) {
          var at = localTime(expiresMs);
          expiryEl.textContent = 'Link expires in ' + formatLeft(ms).text + (at ? ' (at ' + at + ')' : '') +
            '. Files are deleted automatically after that.';
        }
      }
      tick();
      timer = setInterval(tick, 1000);
      if (doneCard && doneCard.scrollIntoView) {
        try { doneCard.scrollIntoView({ block: 'nearest' }); } catch (e) {}
      }
      if (copyBtn) { try { copyBtn.focus({ preventScroll: true }); } catch (e) {} }
    }

    function startShare() {
      if (busy) return;
      var total = totalBytes();
      if (!files.length) return;
      if (total > maxBytes) {
        showMessage('Remove a file or choose smaller files so the total is at most 1 GB.', 'is-error');
        return;
      }
      var pending = files.filter(function (item) { return item.status !== 'done'; });
      if (!pending.length) { if (share) showDone(); return; }
      busy = true;
      pendingCountCache = pending.length;
      showMessage('');
      if (doneCard) doneCard.hidden = true;
      if (copyStatus) copyStatus.hidden = true;
      if (progressCard) progressCard.hidden = false;
      if (retryBtn) retryBtn.hidden = true;
      if (progressText) progressText.textContent = share ? 'Retrying upload...' : 'Creating share link...';
      renderProgressList(0, '', null);
      updateControls();
      var prep = share ? Promise.resolve(share) : createShareRequest();
      prep.then(function (created) {
        share = created || share;
        if (!share || !share.token) throw new Error('Could not create a share link right now.');
        if (!share.expires_at_ms && share.expires_at) {
          var parsed = Date.parse(share.expires_at);
          if (!isNaN(parsed)) share.expires_at_ms = parsed;
        }
        return uploadPending(pending);
      }).then(function () {
        busy = false;
        updateControls();
        showDone();
      }).catch(function (err) {
        busy = false;
        if (progressCard) progressCard.hidden = false;
        if (retryBtn) retryBtn.hidden = false;
        if (progressText) {
          var failed = files.filter(function (item) { return item.status === 'error'; }).length;
          progressText.textContent = failed
            ? 'Upload stopped. ' + failed + ' file' + (failed === 1 ? ' needs' : 's need') + ' another try.'
            : 'Upload stopped.';
        }
        updateControls();
        var msg = (err && err.message) ? String(err.message) : 'Upload failed. Try again.';
        showMessage(msg, 'is-error');
      });
    }

    function copyLink() {
      if (!linkInput || !linkInput.value) return;
      function done(ok) {
        if (copyStatus) {
          copyStatus.textContent = ok ? 'Link copied to clipboard.' : 'Select the link and copy it manually.';
          copyStatus.className = 'fs-message' + (ok ? ' is-ok' : ' is-error');
          copyStatus.hidden = false;
        }
        if (ok && copyBtn) {
          copyBtn.textContent = 'Copied';
          copyBtn.setAttribute('aria-live', 'polite');
          if (copyTimer) clearTimeout(copyTimer);
          copyTimer = setTimeout(function () {
            if (copyBtn) copyBtn.textContent = 'Copy link';
            if (copyStatus) copyStatus.hidden = true;
          }, 2400);
        } else if (copyTimer && copyStatus) {
          copyTimer = setTimeout(function () { if (copyStatus) copyStatus.hidden = true; }, 2400);
        }
      }
      function fallback() {
        try {
          linkInput.focus();
          linkInput.select();
          var ok = document.execCommand && document.execCommand('copy');
          done(!!ok);
        } catch (e) { done(false); }
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(linkInput.value).then(function () { done(true); }, fallback);
      } else {
        fallback();
      }
    }

    drop.addEventListener('click', function (e) {
      if (busy) return;
      if (e.target === input) return;
      try { input.click(); } catch (err) {}
    });
    drop.addEventListener('keydown', function (e) {
      if (busy) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        try { input.click(); } catch (err) {}
      }
    });
    input.addEventListener('click', function (e) { e.stopPropagation(); });
    input.addEventListener('change', function () {
      addFiles(input.files);
      try { input.value = ''; } catch (e) {}
    });
    ['dragenter', 'dragover'].forEach(function (evt) {
      drop.addEventListener(evt, function (e) {
        e.preventDefault();
        e.stopPropagation();
        if (!busy) drop.classList.add('is-drag');
      });
    });
    ['dragleave', 'dragend'].forEach(function (evt) {
      drop.addEventListener(evt, function (e) {
        e.preventDefault();
        e.stopPropagation();
        drop.classList.remove('is-drag');
      });
    });
    drop.addEventListener('drop', function (e) {
      e.preventDefault();
      e.stopPropagation();
      drop.classList.remove('is-drag');
      if (busy) return;
      if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files);
    });
    // Prevent the browser from navigating when files are dropped outside the zone.
    ['dragover', 'drop'].forEach(function (evt) {
      window.addEventListener(evt, function (e) {
        if (e.target && drop && (e.target === drop || drop.contains(e.target))) return;
        e.preventDefault();
      });
    });
    shareBtn.addEventListener('click', startShare);
    if (retryBtn) retryBtn.addEventListener('click', startShare);
    if (clearBtn) clearBtn.addEventListener('click', resetAll);
    if (newBtn) newBtn.addEventListener('click', resetAll);
    if (copyBtn) copyBtn.addEventListener('click', copyLink);

    renderSelected();
    updateControls();
  }
})();
