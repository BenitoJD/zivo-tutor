/* Standalone mini-apps: Audio lessons, SQL playground and Sharing center. */
(function () {
  'use strict';
  var surface = document.body ? document.body.getAttribute('data-surface') : '';
  if (surface === 'audio-lessons') bootAudioLessons();
  else if (surface === 'sql') bootSql();
  else if (surface === 'sharing') bootSharing();

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function btn(label, cls, onClick, opts) {
    opts = opts || {};
    var b = el('button', cls || 'pg-btn', label);
    b.type = 'button';
    if (opts.id) b.id = opts.id;
    if (opts.disabled) b.disabled = true;
    if (opts.aria) b.setAttribute('aria-label', opts.aria);
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function api(url, opts) {
    return fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, opts || {})).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        return { ok: r.ok, status: r.status, data: data || {} };
      });
    }).catch(function () { return { ok: false, status: 0, data: {} }; });
  }
  function jsonOpts(method, body) {
    return { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) };
  }
  function errText(res, fallback) {
    return String((res && res.data && res.data.error) || fallback || 'Something went wrong.').slice(0, 240);
  }
  function head(host, icon, kicker, title, sub, actions) {
    if (typeof window.pageHeader === 'function') {
      host.appendChild(window.pageHeader(icon, kicker, title, sub, actions || []));
    } else {
      var h = el('header', 'page-head');
      var t = el('div', 'page-head-main');
      t.appendChild(el('h1', 'page-title', title));
      h.appendChild(t);
      host.appendChild(h);
    }
  }
  function copyText(text, done) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(String(text || '')).then(function () { done(true); }, function () { done(false); });
      return;
    }
    try {
      var ta = document.createElement('textarea');
      ta.value = String(text || '');
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand && document.execCommand('copy');
      document.body.removeChild(ta);
      done(!!ok);
    } catch (e) { done(false); }
  }

  /* ── Audio lessons ─────────────────────────────────────────────────── */
  function bootAudioLessons() {
    var host = $('toolApp');
    if (!host) return;
    var state = { lessons: [], current: null, busy: false, timers: {}, player: { audio: null, token: 0, index: 0, playing: false } };
    host.textContent = '';
    var stack = el('div', 'ta-stack');
    var headerActions = [{ label: 'Refresh', cls: 'pg-btn', id: 'taLessonRefresh', onClick: function () { setStatus('', ''); loadLessons(); } }];
    head(host, 'audiobooks', 'Audio lessons', 'Zivo Audio lessons',
      'Turn pasted study text into a two-voice lesson with chapters, a transcript and exit questions.', headerActions);
    var grid = el('div', 'ta-grid two');
    var createPanel = el('section', 'ta-panel');
    createPanel.appendChild(el('h2', '', 'Create a lesson'));
    createPanel.appendChild(el('p', 'sub', 'Paste a few paragraphs of study material, give it an optional title, and choose the narration language.'));
    var ta = document.createElement('textarea');
    ta.id = 'taLessonText'; ta.className = 'ta-textarea'; ta.maxLength = 30000; ta.rows = 6;
    ta.placeholder = 'Paste study material or lecture notes here';
    ta.setAttribute('aria-label', 'Study text for an audio lesson');
    createPanel.appendChild(ta);
    var row = el('div', 'ta-row');
    row.style.marginTop = '10px';
    var labelInp = document.createElement('input');
    labelInp.type = 'text'; labelInp.id = 'taLessonLabel'; labelInp.className = 'ta-input';
    labelInp.maxLength = 120; labelInp.placeholder = 'Lesson title (optional)';
    labelInp.style.flex = '1 1 170px';
    var langSel = document.createElement('select');
    langSel.id = 'taLessonLang'; langSel.className = 'ta-select'; langSel.style.flex = '0 1 130px';
    [['en', 'English'], ['es', 'Spanish'], ['hi', 'Hindi'], ['mr', 'Marathi']].forEach(function (x) {
      var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; langSel.appendChild(o);
    });
    var createBtn = btn('Create audio lesson', 'pg-btn is-primary', function () { createLesson(); }, { id: 'taCreateLessonBtn' });
    row.appendChild(labelInp); row.appendChild(langSel); row.appendChild(createBtn);
    createPanel.appendChild(row);
    var status = el('p', 'ta-status'); status.id = 'taLessonStatus'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    createPanel.appendChild(status);
    createPanel.appendChild(el('p', 'ta-note', 'Audio lessons are synthesized in the background. Ready lessons can be played segment by segment with a transcript and exit questions.'));

    var listPanel = el('section', 'ta-panel');
    listPanel.appendChild(el('h2', '', 'Saved lessons'));
    listPanel.appendChild(el('p', 'sub', 'Your latest lessons appear here. Polling updates a lesson while its audio is being built.'));
    var listBox = el('div', 'ta-list'); listBox.id = 'taLessonList';
    listPanel.appendChild(listBox);
    grid.appendChild(createPanel); grid.appendChild(listPanel);
    stack.appendChild(grid);

    var viewer = el('section', 'ta-panel'); viewer.id = 'taLessonViewer'; viewer.hidden = true;
    var viewerHead = el('div', 'ta-item-head');
    var viewerTitle = el('div', ''); viewerHead.appendChild(viewerTitle);
    var viewerClose = btn('Close', 'pg-btn is-sm', function () { closeViewer(); }, { id: 'taLessonViewerClose' });
    viewerHead.appendChild(viewerClose);
    viewer.appendChild(viewerHead);
    var viewerBody = el('div', 'ta-stack'); viewerBody.style.marginTop = '12px';
    viewer.appendChild(viewerBody);
    stack.appendChild(viewer);
    host.appendChild(stack);

    function setStatus(text, cls) {
      status.textContent = text || '';
      status.className = 'ta-status' + (cls ? ' ' + cls : '');
    }
    function langLabel(code) {
      return { en: 'English', es: 'Spanish', hi: 'Hindi', mr: 'Marathi' }[code] || (code || 'English');
    }
    function lessonStatusLabel(l) {
      var st = String(l.status || '');
      if (st === 'ready') return 'Ready';
      if (st === 'failed') return 'Failed';
      if (st === 'generating') return 'Building ' + (Number(l.progress) || 0) + '%';
      return st || 'Saved';
    }
    function loadLessons() {
      return api('/api/audio_lessons?limit=20').then(function (res) {
        if (!res.ok || !res.data.ok) {
          listBox.textContent = '';
          listBox.appendChild(el('div', 'ta-empty', errText(res, 'Could not load audio lessons.')));
          return;
        }
        state.lessons = Array.isArray(res.data.lessons) ? res.data.lessons : [];
        renderList();
        state.lessons.forEach(function (l) { if (l.status === 'generating') pollLesson(l.id); });
      });
    }
    function renderList() {
      listBox.textContent = '';
      if (!state.lessons.length) {
        listBox.appendChild(el('div', 'ta-empty', 'No audio lessons yet. Paste some study text and create your first lesson.'));
        return;
      }
      state.lessons.forEach(function (l) {
        var item = el('div', 'ta-item');
        var top = el('div', 'ta-item-head');
        var left = el('div', '');
        left.appendChild(el('div', 'ta-item-title', l.title || 'Audio lesson'));
        left.appendChild(el('div', 'ta-item-meta', langLabel(l.language) + ' · ' + lessonStatusLabel(l)));
        top.appendChild(left);
        var chipClass = l.status === 'ready' ? ' is-ok' : (l.status === 'failed' ? ' is-err' : '');
        top.appendChild(el('span', 'ta-chip' + chipClass, lessonStatusLabel(l)));
        item.appendChild(top);
        if (l.status === 'failed' && l.error) item.appendChild(el('p', 'ta-muted', String(l.error).slice(0, 200)));
        var acts = el('div', 'ta-row'); acts.style.marginTop = '8px';
        if (l.status === 'ready') acts.appendChild(btn('Play', 'pg-btn is-sm is-primary', function () { openLesson(l.id); }, { aria: 'Play audio lesson ' + (l.title || '') }));
        if (l.status === 'failed' || l.status === 'generating') acts.appendChild(btn('Retry', 'pg-btn is-sm', function () { retryLesson(l.id); }, { aria: 'Retry audio lesson ' + (l.title || '') }));
        acts.appendChild(btn('Delete', 'pg-btn is-sm is-danger', function () { deleteLesson(l.id); }, { aria: 'Delete audio lesson ' + (l.title || '') }));
        item.appendChild(acts);
        listBox.appendChild(item);
      });
    }
    function pollLesson(id) {
      if (state.timers[id]) return;
      var tries = 0;
      function tick() {
        tries += 1;
        api('/api/audio_lessons/' + encodeURIComponent(String(id))).then(function (res) {
          if (!res.ok || !res.data.ok || !res.data.lesson) { state.timers[id] = null; return; }
          var lesson = res.data.lesson;
          var idx = -1;
          for (var i = 0; i < state.lessons.length; i++) if (state.lessons[i].id === lesson.id) { idx = i; break; }
          if (idx >= 0) state.lessons[idx] = lesson; else state.lessons.unshift(lesson);
          renderList();
          if (state.current && state.current.id === lesson.id) renderViewer(lesson);
          if (lesson.status === 'ready' || lesson.status === 'failed' || tries > 120) { state.timers[id] = null; return; }
          state.timers[id] = setTimeout(tick, 1500);
        });
      }
      state.timers[id] = setTimeout(tick, 700);
    }
    function createLesson() {
      if (state.busy) return;
      var text = String(ta.value || '').trim();
      if (text.length < 12) { setStatus('Paste a few sentences of study material first.', 'is-error'); ta.focus(); return; }
      state.busy = true; createBtn.disabled = true;
      setStatus('Building your lesson...', '');
      api('/api/audio_lessons', jsonOpts('POST', {
        source_kind: 'text', text: text, source_label: String(labelInp.value || '').trim(), language: langSel.value
      })).then(function (res) {
        state.busy = false; createBtn.disabled = false;
        if (!res.ok || !res.data.ok || !res.data.lesson) { setStatus(errText(res, 'Could not create that audio lesson.'), 'is-error'); return; }
        var lesson = res.data.lesson;
        state.lessons.unshift(lesson);
        renderList();
        ta.value = '';
        setStatus('Building "' + (lesson.title || 'Audio lesson') + '"...', '');
        if (lesson.status !== 'ready') pollLesson(lesson.id);
        openLesson(lesson.id);
      });
    }
    function retryLesson(id) {
      api('/api/audio_lessons/' + encodeURIComponent(String(id)) + '/retry', jsonOpts('POST', {})).then(function (res) {
        if (!res.ok || !res.data.ok) { toast(errText(res, 'Could not retry that lesson.')); return; }
        if (res.data.lesson) {
          for (var i = 0; i < state.lessons.length; i++) if (state.lessons[i].id === res.data.lesson.id) state.lessons[i] = res.data.lesson;
          renderList();
        }
        pollLesson(id);
        toast('Retrying audio lesson');
      });
    }
    function deleteLesson(id) {
      api('/api/audio_lessons/' + encodeURIComponent(String(id)), { method: 'DELETE' }).then(function (res) {
        if (!res.ok || !res.data.ok) { toast(errText(res, 'Could not delete that lesson.')); return; }
        state.lessons = state.lessons.filter(function (l) { return l.id !== id; });
        if (state.timers[id]) { clearTimeout(state.timers[id]); state.timers[id] = null; }
        if (state.current && state.current.id === id) closeViewer();
        renderList();
        toast('Audio lesson deleted');
      });
    }
    function stopAudio() {
      state.player.token += 1;
      state.player.playing = false;
      try {
        if (state.player.audio) {
          state.player.audio.onended = null;
          state.player.audio.onerror = null;
          state.player.audio.pause();
          state.player.audio.removeAttribute('src');
        }
      } catch (e) {}
    }
    function closeViewer() {
      stopAudio();
      state.current = null;
      viewer.hidden = true;
    }
    function openLesson(id) {
      stopAudio();
      state.player.index = 0;
      api('/api/audio_lessons/' + encodeURIComponent(String(id))).then(function (res) {
        if (!res.ok || !res.data.ok || !res.data.lesson) { toast(errText(res, 'Could not open that lesson.')); return; }
        state.current = res.data.lesson;
        renderViewer(state.current);
        if (state.current.status === 'generating') pollLesson(state.current.id);
      });
    }
    function renderViewer(lesson) {
      if (!lesson) return;
      viewer.hidden = false;
      viewerTitle.textContent = '';
      viewerTitle.appendChild(el('div', 'ta-item-title', lesson.title || 'Audio lesson'));
      viewerTitle.appendChild(el('div', 'ta-item-meta', langLabel(lesson.language) + ' · ' + lessonStatusLabel(lesson)));
      viewerBody.textContent = '';
      if (lesson.status === 'generating') {
        viewerBody.appendChild(el('p', 'ta-muted', 'Building your lesson audio. Progress: ' + String(Number(lesson.progress) || 0) + '%.'));
        return;
      }
      if (lesson.status === 'failed') {
        viewerBody.appendChild(el('p', 'ta-status is-error', 'Audio synthesis failed: ' + String(lesson.error || 'unknown error')));
        viewerBody.appendChild(btn('Retry synthesis', 'pg-btn is-primary', function () { retryLesson(lesson.id); }));
        return;
      }
      var segs = Array.isArray(lesson.segments) ? lesson.segments : [];
      var chapters = Array.isArray(lesson.chapters) ? lesson.chapters : [];
      var controls = el('div', 'ta-row');
      var playBtn = btn(state.player.playing ? 'Pause' : 'Play lesson', 'pg-btn is-primary', function () { togglePlay(); }, { id: 'taLessonPlayBtn' });
      controls.appendChild(playBtn);
      controls.appendChild(btn('Stop', 'pg-btn', function () { stopAudio(); playBtn.textContent = 'Play lesson'; }));
      controls.appendChild(el('span', 'ta-muted', Math.round(Number(lesson.duration_sec) || 0) + ' seconds'));
      viewerBody.appendChild(controls);
      if (chapters.length) {
        var chRow = el('div', 'ta-pill-list');
        chapters.forEach(function (ch) {
          var start = Number(ch.first_segment) || 0;
          var label = String(ch.title || ('Part ' + (Number(ch.index) + 1))) + ' · ' + formatClock(ch.start_sec || 0);
          chRow.appendChild(btn(label, '', function () { playSegment(start); }));
        });
        viewerBody.appendChild(chRow);
      }
      var transcript = el('div', 'ta-transcript');
      transcript.id = 'taLessonTranscript';
      segs.forEach(function (seg, idx) {
        var b = el('button', 'ta-seg');
        b.type = 'button'; b.dataset.seg = String(idx);
        if (idx === Number(state.player.index || 0) && state.player.playing) b.classList.add('is-current');
        b.appendChild(el('b', '', seg.speaker === 'host' ? 'Host' : 'Guest'));
        b.appendChild(el('span', '', String(seg.text || '')));
        b.addEventListener('click', function () { playSegment(idx); });
        transcript.appendChild(b);
      });
      viewerBody.appendChild(transcript);
      var qs = Array.isArray(lesson.exit_questions) ? lesson.exit_questions : [];
      if (qs.length) {
        var qWrap = el('div', 'ta-stack');
        qWrap.appendChild(el('div', 'ta-label', 'Exit questions'));
        qs.forEach(function (q) {
          var det = document.createElement('details');
          det.className = 'ta-note';
          var sum = document.createElement('summary');
          sum.textContent = String(q.question || 'Question');
          det.appendChild(sum);
          det.appendChild(el('p', 'ta-muted', String(q.answer || '')));
          qWrap.appendChild(det);
        });
        viewerBody.appendChild(qWrap);
      }
      function togglePlay() {
        if (state.player.playing) {
          try { state.player.audio.pause(); } catch (e) {}
          state.player.playing = false;
          playBtn.textContent = 'Play lesson';
          return;
        }
        if (state.player.audio && state.player.audio.src && !state.player.audio.ended) {
          try { state.player.audio.play(); } catch (e) {}
          state.player.playing = true;
          playBtn.textContent = 'Pause';
          return;
        }
        playSegment(state.player.index || 0);
      }
      function playSegment(idx) {
        if (!segs.length) return;
        idx = Math.max(0, Math.min(segs.length - 1, Number(idx) || 0));
        var seg = segs[idx];
        if (!seg || !seg.audio_b64) { toast('That lesson segment has no audio yet.'); return; }
        stopAudio();
        var token = state.player.token;
        state.player.lesson = lesson;
        state.player.index = idx;
        state.player.playing = true;
        if (!state.player.audio) state.player.audio = new Audio();
        var au = state.player.audio;
        au.onended = function () {
          if (token !== state.player.token) return;
          if (idx + 1 < segs.length) playSegment(idx + 1);
          else { state.player.playing = false; var b = $('taLessonPlayBtn'); if (b) b.textContent = 'Play lesson'; }
        };
        au.onerror = function () { state.player.playing = false; toast('Audio playback failed.'); };
        au.src = 'data:audio/wav;base64,' + seg.audio_b64;
        try { au.currentTime = 0; } catch (e) {}
        var pb = $('taLessonPlayBtn'); if (pb) pb.textContent = 'Pause';
        Array.prototype.forEach.call(transcript.querySelectorAll('.ta-seg'), function (b) {
          if (Number(b.dataset.seg) === idx) b.classList.add('is-current'); else b.classList.remove('is-current');
        });
        var p = au.play();
        if (p && p.catch) p.catch(function () { state.player.playing = false; toast('Audio was blocked. Press Play lesson again.'); });
      }
    }
    function formatClock(sec) {
      var s = Math.max(0, Math.round(Number(sec) || 0));
      var m = Math.floor(s / 60); s = s % 60;
      return m + ':' + (s < 10 ? '0' : '') + s;
    }
    loadLessons();
  }

  /* ── SQL playground ────────────────────────────────────────────────── */
  function bootSql() {
    var host = $('toolApp');
    if (!host) return;
    host.textContent = '';
    head(host, 'practice', 'SQL playground', 'Zivo SQL playground',
      'Pick a sample dataset, read its schema, then write a read-only SELECT query and see the result table.');
    var state = { datasets: [], dataset: 'school', loading: false };
    var stack = el('div', 'ta-stack');
    var grid = el('div', 'ta-grid sql');
    var left = el('section', 'ta-panel');
    left.appendChild(el('h2', '', 'Dataset'));
    left.appendChild(el('p', 'sub', 'Choose a sample database to explore. Data is rebuilt fresh for every query.'));
    var field = el('div', 'ta-field');
    field.appendChild(el('label', 'ta-label', 'Sample dataset'));
    var sel = document.createElement('select');
    sel.id = 'taSqlDataset'; sel.className = 'ta-select';
    field.appendChild(sel);
    left.appendChild(field);
    var desc = el('p', 'ta-muted'); desc.id = 'taSqlDesc';
    left.appendChild(desc);
    var schema = el('pre', 'ta-schema'); schema.id = 'taSqlSchema';
    schema.style.marginTop = '10px';
    left.appendChild(schema);
    var right = el('section', 'ta-panel');
    right.appendChild(el('h2', '', 'Run a query'));
    right.appendChild(el('p', 'sub', 'Only SELECT statements are allowed. Press Ctrl or Cmd and Enter to run.'));
    var ta = document.createElement('textarea');
    ta.id = 'taSqlInput'; ta.className = 'ta-textarea ta-sql-textarea'; ta.spellcheck = false;
    ta.setAttribute('aria-label', 'SQL query');
    ta.placeholder = 'SELECT * FROM students LIMIT 10;';
    right.appendChild(ta);
    var row = el('div', 'ta-row'); row.style.marginTop = '10px';
    var runBtn = btn('Run query', 'pg-btn is-primary', function () { runQuery(); }, { id: 'taSqlRun' });
    var resetBtn = btn('Reset', 'pg-btn', function () { ta.value = ''; resultBox.textContent = ''; setStatus(''); ta.focus(); }, { id: 'taSqlReset' });
    row.appendChild(runBtn); row.appendChild(resetBtn);
    right.appendChild(row);
    var status = el('p', 'ta-status'); status.id = 'taSqlStatus'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    right.appendChild(status);
    var resultBox = el('div', ''); resultBox.id = 'taSqlResult';
    right.appendChild(resultBox);
    grid.appendChild(left); grid.appendChild(right);
    stack.appendChild(grid);
    host.appendChild(stack);

    function setStatus(text, cls) { status.textContent = text || ''; status.className = 'ta-status' + (cls ? ' ' + cls : ''); }
    function currentDataset() {
      for (var i = 0; i < state.datasets.length; i++) if (state.datasets[i].name === state.dataset) return state.datasets[i];
      return state.datasets[0] || null;
    }
    function updateDataset() {
      var d = currentDataset();
      if (!d) return;
      desc.textContent = d.description || '';
      schema.textContent = d.sql || 'Schema unavailable.';
      var table = d.tables && d.tables[0] ? d.tables[0].name : 'students';
      ta.placeholder = 'SELECT * FROM ' + table + ' LIMIT 10;';
      if (!ta.value.trim()) ta.value = 'SELECT * FROM ' + table + ' LIMIT 10;';
    }
    function loadDatasets() {
      api('/api/sql/datasets').then(function (res) {
        if (!res.ok || !res.data.ok || !Array.isArray(res.data.datasets)) {
          setStatus(errText(res, 'Could not load SQL datasets.'), 'is-error');
          return;
        }
        state.datasets = res.data.datasets;
        sel.textContent = '';
        state.datasets.forEach(function (d) {
          var o = document.createElement('option');
          o.value = d.name; o.textContent = (d.title || d.name) + ' (' + d.name + ')';
          sel.appendChild(o);
        });
        if (!state.datasets.some(function (d) { return d.name === state.dataset; }) && state.datasets[0]) state.dataset = state.datasets[0].name;
        sel.value = state.dataset;
        updateDataset();
      });
    }
    sel.addEventListener('change', function () { state.dataset = sel.value; ta.value = ''; resultBox.textContent = ''; setStatus(''); updateDataset(); });
    ta.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); runQuery(); }
    });
    function renderResult(cols, rows, truncated) {
      resultBox.textContent = '';
      if (!cols.length) { resultBox.appendChild(el('div', 'ta-empty', 'No columns returned.')); return; }
      var wrap = el('div', 'ta-table-wrap');
      var table = el('table', 'ta-table');
      var thead = document.createElement('thead');
      var trh = document.createElement('tr');
      cols.forEach(function (c) { var th = document.createElement('th'); th.textContent = String(c); trh.appendChild(th); });
      thead.appendChild(trh); table.appendChild(thead);
      var tbody = document.createElement('tbody');
      rows.forEach(function (row) {
        var tr = document.createElement('tr');
        row.forEach(function (v) {
          var td = document.createElement('td');
          if (v === null || v === undefined) { td.textContent = 'NULL'; td.className = 'is-null'; }
          else td.textContent = String(v);
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody); wrap.appendChild(table); resultBox.appendChild(wrap);
      if (truncated) resultBox.appendChild(el('p', 'ta-muted', 'Showing the first rows only.'));
    }
    function runQuery() {
      if (state.loading) return;
      var sql = String(ta.value || '').trim();
      if (!sql) { setStatus('Write a SQL query first.', 'is-error'); ta.focus(); return; }
      state.loading = true; runBtn.disabled = true; runBtn.textContent = 'Running...';
      setStatus('Running query...', '');
      api('/api/sql/run', jsonOpts('POST', { dataset: state.dataset, sql: sql, max_rows: 100 })).then(function (res) {
        state.loading = false; runBtn.disabled = false; runBtn.textContent = 'Run query';
        if (!res.ok || !res.data.ok) {
          resultBox.textContent = '';
          setStatus(errText(res, 'Could not run that query.'), 'is-error');
          return;
        }
        var cols = Array.isArray(res.data.columns) ? res.data.columns : [];
        var rows = Array.isArray(res.data.rows) ? res.data.rows : [];
        renderResult(cols, rows, !!res.data.truncated);
        setStatus(rows.length + ' row(s) returned.' + (res.data.truncated ? ' Showing the first ' + rows.length + '.' : ''), 'is-ok');
      });
    }
    loadDatasets();
  }

  /* ── Sharing center ────────────────────────────────────────────────── */
  function bootSharing() {
    var host = $('toolApp');
    if (!host) return;
    host.textContent = '';
    var state = { kind: 'note', notes: [], diagrams: [], proofs: [], itemsLoaded: false, shares: [], reports: [], lastUrl: '' };
    var actions = [{ label: 'Refresh', cls: 'pg-btn', id: 'taShareRefresh', onClick: function () { loadAll(); } }];
    head(host, 'fileshare', 'Sharing', 'Zivo Sharing',
      'Create and manage share links for notes, diagrams and learning reports. Revoke any link when you are done.', actions);
    var stack = el('div', 'ta-stack');

    var createPanel = el('section', 'ta-panel');
    createPanel.appendChild(el('h2', '', 'Create a share link'));
    createPanel.appendChild(el('p', 'sub', 'Pick a note or diagram, or create a learning report share, then copy the public link.'));
    var form = el('div', 'ta-share-form');
    var kindWrap = el('div', 'ta-field');
    kindWrap.appendChild(el('label', 'ta-label', 'What to share'));
    var kindSel = document.createElement('select'); kindSel.id = 'taShareKind'; kindSel.className = 'ta-select';
    [['note', 'Note'], ['diagram', 'Diagram'], ['report', 'Learning report'], ['proof', 'Signed proof']].forEach(function (x) {
      var o = document.createElement('option'); o.value = x[0]; o.textContent = x[1]; kindSel.appendChild(o);
    });
    kindWrap.appendChild(kindSel);
    var itemWrap = el('div', 'ta-field');
    itemWrap.appendChild(el('label', 'ta-label', 'Item'));
    var itemSel = document.createElement('select'); itemSel.id = 'taShareItem'; itemSel.className = 'ta-select';
    itemWrap.appendChild(itemSel);
    var expiryWrap = el('div', 'ta-field');
    expiryWrap.appendChild(el('label', 'ta-label', 'Expires in days'));
    var expiry = document.createElement('input');
    expiry.type = 'number'; expiry.id = 'taShareDays'; expiry.className = 'ta-input'; expiry.min = '1'; expiry.max = '365'; expiry.value = '30';
    expiryWrap.appendChild(expiry);
    var createBtn = btn('Create link', 'pg-btn is-primary', function () { createShare(); }, { id: 'taShareCreate' });
    form.appendChild(kindWrap); form.appendChild(itemWrap); form.appendChild(expiryWrap);
    var actionWrap = el('div', 'ta-field'); actionWrap.appendChild(el('span', 'ta-label', ' ')); actionWrap.appendChild(createBtn);
    form.appendChild(actionWrap);
    createPanel.appendChild(form);
    var status = el('p', 'ta-status'); status.id = 'taShareStatus'; status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    createPanel.appendChild(status);
    var resultBox = el('div', 'ta-share-url'); resultBox.id = 'taShareResult'; resultBox.hidden = true;
    var urlCode = el('code', ''); urlCode.id = 'taShareUrl';
    var copyBtn = btn('Copy link', 'pg-btn is-sm', function () {
      copyText(urlCode.textContent, function (ok) { toast(ok ? 'Share link copied' : 'Select the link and copy it manually.'); });
    });
    var openLink = el('a', 'pg-btn is-sm', 'Open link'); openLink.target = '_blank'; openLink.rel = 'noopener';
    resultBox.appendChild(urlCode); resultBox.appendChild(copyBtn); resultBox.appendChild(openLink);
    createPanel.appendChild(resultBox);
    stack.appendChild(createPanel);

    var listPanel = el('section', 'ta-panel');
    listPanel.appendChild(el('h2', '', 'Your share links'));
    listPanel.appendChild(el('p', 'sub', 'Active and revoked links from this workspace. Public pages are not indexed by search engines.'));
    var listBox = el('div', 'ta-list'); listBox.id = 'taShareList';
    listPanel.appendChild(listBox);
    stack.appendChild(listPanel);
    host.appendChild(stack);

    function setStatus(text, cls) { status.textContent = text || ''; status.className = 'ta-status' + (cls ? ' ' + cls : ''); }
    function loadItems() {
      return Promise.all([
        api('/api/notes?limit=60'),
        api('/api/diagrams?limit=60'),
        api('/api/proofs')
      ]).then(function (out) {
        state.notes = (out[0].ok && out[0].data.ok && Array.isArray(out[0].data.notes)) ? out[0].data.notes : [];
        state.diagrams = (out[1].ok && out[1].data.ok && Array.isArray(out[1].data.diagrams)) ? out[1].data.diagrams : [];
        state.proofs = (out[2].ok && out[2].data.ok && Array.isArray(out[2].data.proofs)) ? out[2].data.proofs : [];
        state.itemsLoaded = true;
        fillItems();
      });
    }
    function fillItems() {
      itemSel.textContent = '';
      if (state.kind === 'report') {
        itemSel.disabled = true;
        var o = document.createElement('option'); o.value = ''; o.textContent = 'Learning report (no item needed)'; itemSel.appendChild(o);
        return;
      }
      itemSel.disabled = false;
      var list = state.kind === 'note' ? state.notes : (state.kind === 'diagram' ? state.diagrams : state.proofs);
      if (!list.length) {
        var emptyLabel = state.kind === 'proof' ? 'No signed proofs yet' : ('No ' + state.kind + 's yet');
        var empty = document.createElement('option'); empty.value = ''; empty.textContent = emptyLabel;
        itemSel.appendChild(empty);
        return;
      }
      list.forEach(function (item) {
        var opt = document.createElement('option');
        opt.value = String(item.id);
        var title;
        if (state.kind === 'proof') {
          title = (item.title || item.topic || 'Signed proof') + (item.score != null ? ' · score ' + Math.round(Number(item.score)) : '');
        } else {
          title = item.title || (item.content && item.content.title) || (item.spec && item.spec.meta && item.spec.meta.title) || (item.kind || 'Untitled');
        }
        opt.textContent = String(title).slice(0, 90);
        itemSel.appendChild(opt);
      });
    }
    kindSel.addEventListener('change', function () {
      state.kind = kindSel.value;
      fillItems();
      var isReport = state.kind === 'report';
      expiry.max = isReport ? '90' : '365';
      if (Number(expiry.value) > Number(expiry.max)) expiry.value = expiry.max;
      resultBox.hidden = true;
      setStatus('', '');
    });
    function loadAll() {
      return Promise.all([
        api('/api/shares'),
        loadItems()
      ]).then(function (out) {
        var res = out[0];
        if (!res.ok || !res.data.ok) {
          listBox.textContent = '';
          listBox.appendChild(el('div', 'ta-empty', errText(res, 'Could not load share links.')));
          return;
        }
        state.shares = Array.isArray(res.data.shares) ? res.data.shares : [];
        state.reports = Array.isArray(res.data.reports) ? res.data.reports : [];
        renderShares();
      });
    }
    function renderShares() {
      listBox.textContent = '';
      var rows = [];
      state.shares.forEach(function (s) {
        rows.push({
          type: 'Artifact', kind: String(s.kind || 'share'), id: s.id, item_id: s.item_id,
          active: !!s.active, views: Number(s.view_count) || 0, expires_at: s.expires_at, created_at: s.created_at,
          revoke: function () { return api('/api/share/' + encodeURIComponent(String(s.id)), { method: 'DELETE' }); }
        });
      });
      state.reports.forEach(function (s) {
        rows.push({
          type: 'Report', kind: 'report', id: s.id, item_id: 0,
          active: !!s.active, views: Number(s.view_count) || 0, expires_at: s.expires_at, created_at: s.created_at,
          revoke: function () { return api('/api/report/shares/' + encodeURIComponent(String(s.id)), { method: 'DELETE' }); }
        });
      });
      if (!rows.length) {
        listBox.appendChild(el('div', 'ta-empty', 'No share links yet. Create a note, diagram or report link above.'));
        return;
      }
      rows.forEach(function (row) {
        var item = el('div', 'ta-item ta-share-item' + (row.active ? '' : ' is-revoked'));
        var top = el('div', 'ta-item-head');
        var left = el('div', '');
        var kindLabel = row.kind === 'explain_back' ? 'proof' : row.kind;
        left.appendChild(el('div', 'ta-item-title', row.type + ' · ' + kindLabel + (row.item_id ? ' #' + row.item_id : '')));
        var bits = [];
        if (row.expires_at) bits.push('Expires ' + String(row.expires_at).slice(0, 10));
        if (row.views) bits.push(row.views + (row.views === 1 ? ' view' : ' views'));
        if (row.created_at) bits.push('Created ' + String(row.created_at).slice(0, 10));
        left.appendChild(el('div', 'ta-item-meta', bits.join(' · ') || 'Share link'));
        top.appendChild(left);
        top.appendChild(el('span', 'ta-chip' + (row.active ? ' is-ok' : ''), row.active ? 'Active' : 'Revoked'));
        item.appendChild(top);
        if (row.active) {
          var acts = el('div', 'ta-row'); acts.style.marginTop = '8px';
          acts.appendChild(btn('Revoke', 'pg-btn is-sm is-danger', function () {
            row.revoke().then(function (res) {
              if (!res.ok || !res.data.ok) { toast(errText(res, 'Could not revoke that link.')); return; }
              toast('Share link revoked');
              loadAll();
            });
          }));
          item.appendChild(acts);
        }
        listBox.appendChild(item);
      });
    }
    function createShare() {
      var maxDays = state.kind === 'report' ? 90 : 365;
      var days = Math.max(1, Math.min(maxDays, Number(expiry.value) || 30));
      expiry.value = String(days);
      var req;
      if (state.kind === 'report') {
        req = api('/api/report/shares', jsonOpts('POST', { expires_days: days }));
      } else if (state.kind === 'proof') {
        var proofId = Number(itemSel.value || 0);
        if (!proofId) { setStatus('Choose a signed proof to share first.', 'is-error'); return; }
        req = api('/api/proofs/' + encodeURIComponent(String(proofId)) + '/share', jsonOpts('POST', { expires_days: days, disclosure_level: 'summary' }));
      } else {
        var id = Number(itemSel.value || 0);
        if (!id) { setStatus('Choose a ' + state.kind + ' to share first.', 'is-error'); return; }
        req = api('/api/share', jsonOpts('POST', { kind: state.kind, item_id: id, expires_days: days }));
      }
      createBtn.disabled = true;
      resultBox.hidden = true;
      setStatus('Creating link...', '');
      req.then(function (res) {
        createBtn.disabled = false;
        if (!res.ok || !res.data.ok || !res.data.share) {
          setStatus(errText(res, 'Could not create that share link.'), 'is-error');
          return;
        }
        var share = res.data.share;
        var url = share.url || (share.token ? (state.kind === 'report' ? '/share/report/' : '/s/') + share.token : '');
        var full = url ? (url.indexOf('http') === 0 ? url : window.location.origin + url) : '';
        state.lastUrl = full;
        urlCode.textContent = full;
        openLink.href = full || '#';
        resultBox.hidden = !full;
        setStatus('Share link created. Copy it and send it to the person who needs it.', 'is-ok');
        loadAll();
      });
    }
    loadAll();
  }
})();
