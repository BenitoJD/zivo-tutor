/* Zivo MCQ admin console: owner-only live view of catalog generation.
   Fetches GET /api/admin/mcq/status and renders every section with DOM nodes. */
(function () {
  'use strict';
  if (window.ZivoMcqAdmin && window.ZivoMcqAdmin.__installed) return;

  var STATUS_URL = '/api/admin/mcq/status?recent=200&active=200';
  var REFRESH_MS = 5000;
  var ISSUE_CLASS = { critical: 'is-critical', warn: 'is-warn', info: 'is-info', ok: 'is-ok' };
  var ISSUE_TAG = { critical: 'Critical', warn: 'Warning', info: 'Info', ok: 'Healthy' };
  var STATE_LABEL = { ok: 'Healthy', attention: 'Needs attention', blocked: 'Blocked', error: 'Unavailable', loading: 'Loading' };
  var JOB_LABELS = {
    'zivo.catalog.refill': 'Catalog refill',
    'zivo.catalog.news_refresh': 'Current affairs refresh',
    'zivo.catalog.report_triage': 'Report triage',
    'zivo.dag.mcq.batch_io': 'Studio MCQ batch',
    'zivo.dag.mcq.finalize_io': 'Studio MCQ finalize',
    'zivo.mcq.analyze_cpu': 'MCQ analyze (CPU)'
  };
  var TOPIC_VIEW = {
    complete: ['At target', 'is-ok'],
    cooking: ['Cooking', 'is-live'],
    pending: ['Waiting for planner', ''],
    queued: ['Queued', 'is-info'],
    no_source: ['No source', 'is-warn'],
    waiting_source: ['Needs source', 'is-warn'],
    failed: ['Last run failed', 'is-bad'],
    no_progress: ['Zero items', 'is-warn']
  };
  var TASK_CLASS = { done: 'is-ok', failed: 'is-bad', queued: '', submitted: 'is-info', running: 'is-live' };
  var ETA_CLASS = { succeeded: 'is-ok', failed: 'is-bad', running: 'is-live', queued: 'is-info', cancelled: '' };

  var state = {
    data: null,
    interval: 5,
    timer: 0,
    loading: false,
    seq: 0,
    lastOk: 0
  };

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }
  function append(parent) {
    for (var i = 1; i < arguments.length; i++) {
      var child = arguments[i];
      if (child === null || child === undefined) continue;
      if (Array.isArray(child)) { child.forEach(function (c) { if (c !== null && c !== undefined) parent.appendChild(c); }); }
      else parent.appendChild(child);
    }
    return parent;
  }
  function badge(text, cls) {
    return el('span', 'adm-badge' + (cls ? ' ' + cls : ''), text || '');
  }
  function badgeCell(text, cls) {
    var td = el('td');
    td.appendChild(badge(text, cls));
    return td;
  }
  function num(v) {
    var n = Number(v);
    if (!isFinite(n)) return '0';
    try { return n.toLocaleString('en-IN'); } catch (e) { return String(n); }
  }
  function pct(v) {
    var n = Number(v);
    if (!isFinite(n)) return '0%';
    return (Math.round(n * 10) / 10) + '%';
  }
  function clampPct(v) {
    var n = Number(v);
    if (!isFinite(n)) return 0;
    return Math.max(0, Math.min(100, n));
  }
  function age(sec) {
    var s = Number(sec);
    if (!isFinite(s) || s < 0) s = 0;
    s = Math.round(s);
    if (s < 60) return s + 's';
    var m = Math.floor(s / 60), rem = s % 60;
    if (m < 60) return m + 'm' + (rem ? ' ' + rem + 's' : '');
    var h = Math.floor(m / 60), rm = m % 60;
    if (h < 24) return h + 'h' + (rm ? ' ' + rm + 'm' : '');
    var d = Math.floor(h / 24), rh = h % 24;
    return d + 'd' + (rh ? ' ' + rh + 'h' : '');
  }
  function when(iso) {
    if (!iso) return '-';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    var opts = { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' };
    try { return d.toLocaleString([], opts); } catch (e) { return d.toISOString(); }
  }
  function clock(iso) {
    if (!iso) return '-';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return '-';
    try { return d.toLocaleTimeString(); } catch (e) { return d.toISOString(); }
  }
  function shortText(value, limit) {
    var text = String(value === undefined || value === null ? '' : value).replace(/\s+/g, ' ').trim();
    if (!limit || text.length <= limit) return text;
    return text.slice(0, limit - 1) + '...';
  }
  function safeLink(url) {
    return typeof url === 'string' && /^https?:\/\//i.test(url.trim());
  }
  function fact(label, value, wide) {
    var box = el('div', 'adm-fact' + (wide ? ' wide' : ''));
    append(box, el('span', '', label), el('b', '', value));
    return box;
  }
  function chip(label, value, cls) {
    var node = el('span', 'adm-chip' + (cls ? ' ' + cls : ''));
    append(node, document.createTextNode(label + ' '), el('b', '', value));
    return node;
  }
  function miniBar(value, cls) {
    var bar = el('div', 'adm-mini-bar' + (cls ? ' ' + cls : ''));
    var fill = el('i');
    fill.style.width = clampPct(value) + '%';
    bar.appendChild(fill);
    return bar;
  }
  function emptyRow(tbody, cols, text) {
    var tr = el('tr');
    var td = el('td', 'adm-empty', text);
    td.colSpan = cols;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }
  function errorSummary(issue) {
    if (!issue) return '';
    return issue.title + (issue.detail ? ': ' + issue.detail : '');
  }

  // -- Overview --------------------------------------------------------------
  function renderStatus(data) {
    var banner = $('statusBanner');
    var st = data.state || 'error';
    banner.dataset.state = st;
    $('statusPill').textContent = STATE_LABEL[st] || st;
    $('statusHeadline').textContent = data.headline || 'Generation status';
    var p = data.progress || {};
    var q = data.queue || {};
    var t = data.throughput || {};
    var pl = data.planner || {};
    var bits = [];
    if (p.topics) bits.push(num(p.at_target) + ' of ' + num(p.topics) + ' topics at target');
    if (p.points_total) bits.push(num(p.points_covered || 0) + ' of ' + num(p.points_total) + ' source points covered');
    bits.push(num(p.approved_single_best || 0) + ' single-best approved');
    bits.push(num(q.active || 0) + ' active tasks');
    bits.push(num(t.saved_24h || 0) + ' saved in 24h');
    if (!Number(q.active) && Number(p.cookable) > 0 && pl.next_tick_in_sec !== undefined && pl.next_tick_in_sec !== null) {
      bits.push(Number(pl.next_tick_in_sec) > 0 ? 'next planner tick in ' + age(pl.next_tick_in_sec) : 'planner tick due now');
    }
    if (data.generated_at) bits.push('snapshot ' + clock(data.generated_at));
    $('statusSummary').textContent = bits.join(' | ');
  }

  function renderKpis(data) {
    var grid = $('kpiGrid');
    clear(grid);
    var items = data.items || {};
    var p = data.progress || {};
    var q = data.queue || {};
    var t = data.throughput || {};
    var d = data.daily || {};

    function kpi(label, valueNode, sub, barValue, barClass) {
      var card = el('div', 'adm-kpi');
      append(card, el('div', 'adm-kpi-label', label));
      var val = el('div', 'adm-kpi-value');
      append(val, valueNode);
      card.appendChild(val);
      if (barValue !== undefined && barValue !== null) card.appendChild(miniBar(barValue, barClass));
      append(card, el('div', 'adm-kpi-sub', sub));
      grid.appendChild(card);
    }

    kpi('Approved questions', document.createTextNode(num(items.approved)),
      'single-best ' + num(items.approved_single_best) + ' | quarantined ' + num(items.quarantined) + ' | retired ' + num(items.retired));

    var coverageVal = document.createDocumentFragment();
    append(coverageVal, document.createTextNode(pct(p.pct)), el('small', '', p.points_total ? ' / ' + num(p.points_total) + ' points' : ' / ' + num(p.goal_all || 0)));
    kpi('Catalog coverage', coverageVal,
      p.points_total
        ? num(p.points_covered || 0) + ' of ' + num(p.points_total) + ' source points covered | ' + num(p.approved_single_best || 0) + ' single-best items'
        : num(p.approved_single_best || 0) + ' single-best items toward ' + num(p.goal_all || 0) + ' target (' + num(p.target_per_topic || 0) + ' per topic)',
      p.pct, p.pct < 40 ? 'is-amber' : '');

    var topicVal = document.createDocumentFragment();
    append(topicVal, document.createTextNode(num(p.at_target)), el('small', '', ' / ' + num(p.topics)));
    kpi('Topics at target', topicVal,
      num(p.below_target) + ' below target | ' + num(p.cookable) + ' cookable | ' + num(p.without_source) + ' without source',
      p.topics ? (100 * Number(p.at_target)) / Number(p.topics) : 0);

    var liveVal = document.createDocumentFragment();
    append(liveVal, document.createTextNode(num(p.cooking || 0)), el('small', '', ' topics cooking'));
    var pl = data.planner || {};
    var liveSub = num(q.active || 0) + ' active tasks | ' + num(d.active || 0) + ' / ' + num(d.max_active || 0) + ' refill slots' +
      (Number(q.stalled) ? ' | ' + num(q.stalled) + ' stalled' : '');
    if (!Number(q.active) && Number(p.cookable) > 0 && pl.next_tick_in_sec !== undefined && pl.next_tick_in_sec !== null) {
      liveSub += ' | next batch ' + (Number(pl.next_tick_in_sec) > 0 ? 'in ' + age(pl.next_tick_in_sec) : 'due now');
      if (Number(pl.last_enqueued) || Number(pl.last_submitted)) {
        liveSub += ', last tick sent ' + num(pl.last_enqueued || pl.last_submitted);
      }
    }
    kpi('Live now', liveVal, liveSub, null);

    kpi('Saved in last 24h', document.createTextNode(num(t.saved_24h)),
      num(t.done_24h) + ' done, ' + num(t.failed_24h) + ' failed | ' + num(items.created_24h) + ' items created | cost $' + (Number(t.cost_24h) || 0).toFixed(2));

    var estValue = document.createDocumentFragment();
    append(estValue, document.createTextNode(num(p.estimated_remaining_tasks)), el('small', '', ' tasks left (est.)'));
    var estSub = num(p.remaining_items_cookable) + ' cookable items remaining';
    if (p.estimated_minutes) estSub += ' | ~' + num(p.estimated_minutes) + ' min at ' + num(d.per_tick) + '/tick';
    if (p.estimated_days) estSub += ' | ' + p.estimated_days + 'd at daily cap';
    kpi('Remaining estimate', estValue, estSub, null);
  }

  // -- Issues ----------------------------------------------------------------
  function renderIssues(data) {
    var host = $('issuesList');
    clear(host);
    var issues = Array.isArray(data.issues) ? data.issues : [];
    if (!issues.length) issues = [{ level: 'ok', title: 'No issues reported', detail: '' }];
    issues.forEach(function (issue) {
      var level = issue.level || 'info';
      var box = el('div', 'adm-issue ' + (ISSUE_CLASS[level] || 'is-info'));
      append(box, el('span', 'adm-issue-tag', ISSUE_TAG[level] || level),
        append(el('div', ''), el('p', 'adm-issue-title', issue.title || ''), el('p', 'adm-issue-detail', issue.detail || '')));
      host.appendChild(box);
    });
  }

  // -- Progress and limits ---------------------------------------------------
  function renderProgress(data) {
    var host = $('progressGrid');
    clear(host);
    var p = data.progress || {};
    var items = data.items || {};
    var t = data.throughput || {};
    var d = data.daily || {};
    var c = data.config || {};

    var card1 = el('div', 'adm-card');
    var head1 = el('div', 'adm-card-head');
    append(head1, el('h3', '', 'Coverage target'), el('span', 'adm-muted', 'single-best pool'));
    card1.appendChild(head1);
    var row = el('div', 'adm-progress-row');
    append(row, el('b', '', pct(p.pct)), el('span', 'adm-muted',
      p.points_total
        ? num(p.points_covered || 0) + ' / ' + num(p.points_total) + ' source points (' + num(p.coverage_angles || 1) + 'x perspectives)'
        : num(p.approved_single_best || 0) + ' / ' + num(p.goal_all || 0) + ' single-best'));
    card1.appendChild(row);
    var bar = el('div', 'adm-big-progress');
    var fill = el('i');
    fill.style.width = clampPct(p.pct) + '%';
    bar.appendChild(fill);
    card1.appendChild(bar);
    append(card1, el('p', 'adm-progress-caption',
      p.points_total
        ? 'Exhaustive coverage: every source point of every active topic gets exam-style questions from linked exam paper formats. Remaining cookable units: ' +
          num(p.remaining_items_cookable || 0) + ' questions.'
        : 'Target is ' + num(p.target_per_topic || 0) + ' single-best items per active topic. Cookable goal (excluding topics without a source) is ' +
          pct(p.cookable_pct) + ' of ' + num(p.goal_cookable || 0) + '.'));

    var facts1 = el('div', 'adm-facts');
    append(facts1,
      fact('Below target', num(p.below_target) + ' topics'),
      fact('Cookable now', num(p.cookable) + ' topics'),
      fact('Cooking now', num(p.cooking) + ' topics'),
      fact('Waiting on source', num(p.waiting_source) + ' topics'),
      fact('No source document', num(p.without_source) + ' topics'),
      fact('Zero-item last run', num(p.no_progress) + ' topics'),
      fact('Failed last run', num(p.failed) + ' topics'),
      fact('Remaining cookable', num(p.remaining_items_cookable) + ' items'),
      fact('Estimated refill tasks', num(p.estimated_remaining_tasks) + ' at batch ' + num(c.batch || 1)),
      fact('Estimated time', num(p.estimated_minutes) + ' min at tick rate | ' + (p.estimated_days || 0) + 'd at daily cap'));
    card1.appendChild(facts1);
    host.appendChild(card1);

    var card2 = el('div', 'adm-card');
    var head2 = el('div', 'adm-card-head');
    append(head2, el('h3', '', 'Pool, budget and throughput'), el('span', 'adm-muted', 'UTC day and rolling windows'));
    card2.appendChild(head2);

    var chips2 = el('div', 'adm-chips');
    append(chips2,
      chip('Approved', num(items.approved)),
      chip('single-best', num(items.approved_single_best)),
      chip('other formats', num(items.approved_other)),
      chip('quarantined', num(items.quarantined), items.quarantined ? 'is-warn' : ''),
      chip('retired', num(items.retired)),
      chip('draft', num(items.draft)),
      chip('total', num(items.total)));
    card2.appendChild(chips2);

    append(card2, el('h4', 'adm-subhead', 'Daily refill budget'));
    var cap = Number(d.cap) || 0;
    var created = Number(d.created_today) || 0;
    var capPct = cap > 0 ? Math.min(100, (100 * created) / cap) : 0;
    card2.appendChild(miniBar(capPct, cap > 0 && created >= cap ? 'is-clay' : ''));
    append(card2, el('p', 'adm-progress-caption',
      num(created) + ' of ' + num(cap) + ' refill tasks created today | ' + num(d.remaining) + ' left | ' +
      num(d.active) + ' of ' + num(d.max_active) + ' active slots used | ' + num(d.per_tick) + ' per tick | ' + num(d.queued_due) + ' due queued'));

    append(card2, el('h4', 'adm-subhead', 'Items created'));
    var facts2 = el('div', 'adm-facts');
    append(facts2,
      fact('Today', num(items.created_today) + ' (' + num(items.approved_today) + ' approved)'),
      fact('Last 24h', num(items.created_24h) + ' (' + num(items.approved_24h) + ' approved)'),
      fact('Last 7 days', num(items.created_7d) + ' created'),
      fact('Last hour', num(items.created_1h) + ' created'),
      fact('Last approved item', items.last_item_at ? when(items.last_item_at) : '-'));
    card2.appendChild(facts2);

    append(card2, el('h4', 'adm-subhead', 'Refill throughput'));
    var pl = data.planner || {};
    var plannerText = 'no tick yet';
    if (pl.last_tick_age_sec !== null && pl.last_tick_age_sec !== undefined) {
      plannerText = num(pl.last_enqueued) + ' queued, ' + num(pl.last_submitted) + ' submitted ' + age(pl.last_tick_age_sec) + ' ago';
      if (pl.next_tick_in_sec !== null && pl.next_tick_in_sec !== undefined) {
        plannerText += ' | next tick ' + (Number(pl.next_tick_in_sec) > 0 ? 'in ' + age(pl.next_tick_in_sec) : 'due now');
      }
    }
    var facts3 = el('div', 'adm-facts');
    append(facts3,
      fact('Last planner tick', plannerText, true),
      fact('Saved today', num(t.saved_today) + ' items'),
      fact('Saved 24h / 1h', num(t.saved_24h) + ' / ' + num(t.saved_1h)),
      fact('Tasks done 24h', num(t.done_24h) + ' (' + num(t.done_today) + ' today)'),
      fact('Tasks failed 24h', num(t.failed_24h) + ' (' + num(t.failed_today) + ' today)'),
      fact('Avg refill duration', (Number(t.avg_sec_24h) || 0).toFixed(1) + 's over 24h'),
      fact('Cost / tokens 24h', '$' + (Number(t.cost_24h) || 0).toFixed(4) + ' | ' + num(t.tokens_24h) + ' tokens'));
    card2.appendChild(facts3);
    host.appendChild(card2);
  }

  // -- Topics ----------------------------------------------------------------
  function topicMatches(topic, query, filter) {
    if (query) {
      var hay = [topic.title, topic.subject, topic.slug, topic.id].join(' ').toLowerCase();
      if (hay.indexOf(query) < 0) return false;
    }
    if (!filter || filter === 'all') return true;
    if (filter === 'open') return topic.state !== 'complete';
    if (filter === 'blocked') return topic.state === 'no_source' || topic.state === 'waiting_source';
    if (filter === 'failed') return topic.state === 'failed';
    if (filter === 'no_progress') return topic.state === 'no_progress';
    return topic.state === filter;
  }

  function renderTopics(data) {
    var tbody = $('topicsBody');
    clear(tbody);
    var topics = Array.isArray(data.topics) ? data.topics : [];
    var query = ($('topicSearch').value || '').trim().toLowerCase();
    var filter = $('topicFilter').value || 'all';
    var shown = 0;
    topics.forEach(function (topic) {
      if (!topicMatches(topic, query, filter)) return;
      shown += 1;
      var tr = el('tr');
      var tdTopic = el('td');
      append(tdTopic, el('div', 'adm-cell-title', topic.title || topic.slug || ('Topic ' + topic.id)), el('div', 'adm-cell-sub', topic.subject || ''));
      tr.appendChild(tdTopic);

      var tdCoverage = el('td');
      var prog = el('div', 'adm-topic-progress');
      var label = el('div', 'adm-progress-label');
      if (topic.points_total) {
        append(label, el('b', '', num(topic.points_covered) + ' / ' + num(topic.points_total) + ' points'),
          el('span', '', topic.gap ? num(topic.gap) + ' items left' : 'full'));
      } else {
        append(label, el('b', '', num(topic.approved) + ' / ' + num(topic.target)), el('span', '', topic.gap ? num(topic.gap) + ' left' : 'full'));
      }
      append(prog, label, miniBar(topic.pct, topic.pct >= 100 ? '' : (topic.pct < 50 ? 'is-clay' : 'is-amber')));
      tdCoverage.appendChild(prog);
      tr.appendChild(tdCoverage);

      var view = TOPIC_VIEW[topic.state] || [topic.state || 'unknown', ''];
      tr.appendChild(badgeCell(view[0], view[1]));

      var tdSrc = el('td');
      append(tdSrc, el('div', '', num(topic.source_docs) + ' active'), el('div', 'adm-cell-sub', topic.latest_source_at ? 'updated ' + when(topic.latest_source_at) : 'no source doc'));
      tr.appendChild(tdSrc);

      var tdTask = el('td');
      var task = topic.active_task || topic.last_task;
      if (task) {
        var tTop = el('div', '');
        append(tTop, badge((topic.active_task ? 'active: ' : '') + (task.status || ''), TASK_CLASS[task.status] || ''),
          document.createTextNode(' #' + num(task.id)));
        append(tdTask, tTop);
        var detailBits = [];
        if (task.saved) detailBits.push('saved ' + num(task.saved));
        if (task.error_code) detailBits.push(task.error_code);
        if (task.reason) detailBits.push(task.reason);
        if (task.last_error) detailBits.push(shortText(task.last_error, 110));
        if (!detailBits.length) detailBits.push(task.attempts ? 'attempt ' + num(task.attempts) + '/' + num(task.max_attempts) : '');
        append(tdTask, el('div', 'adm-cell-sub' + (task.last_error ? ' adm-error-text' : ''), detailBits.join(' | ')));
      } else {
        append(tdTask, el('span', 'adm-muted', 'No task yet'));
      }
      tr.appendChild(tdTask);

      var tdItem = el('td', 'adm-cell-nowrap');
      append(tdItem, el('div', '', topic.last_item_at ? when(topic.last_item_at) : '-'), el('div', 'adm-cell-sub', topic.quarantined ? num(topic.quarantined) + ' quarantined' : ''));
      tr.appendChild(tdItem);
      tbody.appendChild(tr);
    });
    if (!shown) emptyRow(tbody, 6, 'No topics match these filters.');
    var progressNow = data.progress || {};
    $('topicsCount').textContent = progressNow.points_total
      ? 'Showing ' + shown + ' of ' + topics.length + ' active topics. Every source point is covered end to end (' +
        num(progressNow.coverage_angles || 1) + 'x perspectives).'
      : 'Showing ' + shown + ' of ' + topics.length + ' active topics. Topics need ' +
        num(progressNow.target_per_topic || 0) + ' single-best items each.';
    $('topicsSummary').textContent = 'Active catalog topics ordered by lowest progress first. ' +
      num((data.progress || {}).below_target || 0) + ' below target, ' + num((data.progress || {}).cooking || 0) + ' cooking now.';
  }

  // -- Active tasks ----------------------------------------------------------
  function topicLabel(task) {
    if (task.topic_title) return task.topic_title;
    var tgt = task.target || {};
    var scope = tgt.scope || {};
    return scope.title || tgt.title || scope.kind || tgt.kind || '-';
  }
  function topicSub(task) {
    if (task.topic_slug) return task.topic_slug;
    var tgt = task.target || {};
    if (tgt.requested) return 'requested ' + tgt.requested;
    if (tgt.reason) return tgt.reason;
    return task.target && task.target.item_id ? 'item #' + task.target.item_id : '';
  }

  function renderActive(data) {
    var tbody = $('activeBody');
    clear(tbody);
    var tasks = Array.isArray(data.active_tasks) ? data.active_tasks : [];
    var refillActive = 0;
    tasks.forEach(function (task) {
      if (task.kind === 'refill') refillActive += 1;
      var tr = el('tr');
      var tdTask = el('td');
      append(tdTask, el('div', 'adm-cell-title', '#' + num(task.id) + ' ' + task.kind),
        el('div', 'adm-cell-sub', 'priority ' + num(task.priority) + (task.dedupe_key ? ' | ' + shortText(task.dedupe_key, 34) : '')));
      tr.appendChild(tdTask);

      var tdTopic = el('td');
      append(tdTopic, el('div', '', topicLabel(task)), el('div', 'adm-cell-sub', topicSub(task)));
      tr.appendChild(tdTopic);

      var stalled = (task.status === 'submitted' || task.status === 'running') && Number(task.idle_sec) > 600;
      var tdStatus = el('td');
      append(tdStatus, badge(task.status, TASK_CLASS[task.status] || ''));
      if (stalled) append(tdStatus, document.createTextNode(' '), badge('stalled', 'is-bad'));
      tr.appendChild(tdStatus);

      tr.appendChild(el('td', 'adm-cell-nowrap', num(task.attempts) + ' / ' + num(task.max_attempts)));

      var tdAge = el('td', 'adm-cell-nowrap');
      append(tdAge, el('div', '', age(task.age_sec)), el('div', 'adm-cell-sub' + (stalled ? ' adm-warn-text' : ''), 'idle ' + age(task.idle_sec)));
      tr.appendChild(tdAge);

      var tdEta = el('td');
      if (task.eta_job) {
        var eta = task.eta_job;
        var etaTop = el('div');
        etaTop.appendChild(badge(eta.status, ETA_CLASS[eta.status] || ''));
        append(tdEta, etaTop, el('div', 'adm-cell-sub',
          (eta.progress ? num(eta.progress) + '% ' : '') + (eta.stage ? shortText(eta.stage, 40) : shortText(eta.name, 34))));
        if (eta.error) append(tdEta, el('div', 'adm-cell-sub adm-error-text', shortText(eta.error, 90)));
      } else {
        append(tdEta, el('span', 'adm-muted', task.status === 'queued' ? 'waiting for tick' : 'no ETA job'));
      }
      tr.appendChild(tdEta);

      var tdErr = el('td');
      var err = task.last_error || task.error_code || (task.eta_job && task.eta_job.error) || '';
      if (err) append(tdErr, el('div', 'adm-error-text', shortText(err, 180)));
      else append(tdErr, el('span', 'adm-muted', '-'));
      tr.appendChild(tdErr);
      tbody.appendChild(tr);
    });
    if (!tasks.length) emptyRow(tbody, 7, 'No active tasks right now. The ops planner runs every 2 minutes.');
    $('navActiveCount').textContent = String(tasks.length);
    $('navActiveCount').classList.toggle('is-alert', !!Number((data.queue || {}).stalled));
    $('navActiveCount').title = refillActive + ' refill task(s) active';
  }

  // -- Task history ----------------------------------------------------------
  function taskHaystack(task) {
    return [
      task.id, task.kind, task.status, task.topic_title, task.topic_slug, task.dedupe_key,
      task.error_code, task.reason, task.last_error, topicLabel(task), topicSub(task)
    ].join(' ').toLowerCase();
  }

  function buildTaskDetailRow(task) {
    var tr = el('tr', 'adm-row-detail');
    var td = el('td');
    td.colSpan = 8;
    var payload = {
      id: task.id,
      kind: task.kind,
      status: task.status,
      priority: task.priority,
      attempts: task.attempts,
      max_attempts: task.max_attempts,
      dedupe_key: task.dedupe_key,
      target: task.target,
      result: task.result,
      last_error: task.last_error,
      eta_job: task.eta_job,
      created_at: task.created_at,
      updated_at: task.updated_at
    };
    var pre = el('pre', 'adm-detail-pre');
    try { pre.textContent = JSON.stringify(payload, null, 2); } catch (e) { pre.textContent = String(task.last_error || task.result); }
    td.appendChild(pre);
    tr.appendChild(td);
    return tr;
  }

  function renderTasks(data) {
    var tbody = $('tasksBody');
    clear(tbody);
    var tasks = Array.isArray(data.recent_tasks) ? data.recent_tasks : [];
    var query = ($('taskSearch').value || '').trim().toLowerCase();
    var statusFilter = $('taskStatus').value || 'all';
    var kindFilter = $('taskKind').value || 'all';
    var shown = 0;
    tasks.forEach(function (task) {
      if (statusFilter !== 'all' && task.status !== statusFilter) return;
      if (kindFilter !== 'all' && task.kind !== kindFilter) return;
      if (query && taskHaystack(task).indexOf(query) < 0) return;
      shown += 1;
      var tr = el('tr');
      var tdTask = el('td');
      append(tdTask, el('div', 'adm-cell-title', '#' + num(task.id)), el('div', 'adm-cell-sub', task.kind));
      tr.appendChild(tdTask);

      var tdTopic = el('td');
      append(tdTopic, el('div', '', topicLabel(task)), el('div', 'adm-cell-sub', topicSub(task)));
      tr.appendChild(tdTopic);

      tr.appendChild(badgeCell(task.status, TASK_CLASS[task.status] || ''));
      tr.appendChild(el('td', 'adm-cell-nowrap', num(task.attempts) + ' / ' + num(task.max_attempts)));
      tr.appendChild(el('td', 'adm-cell-nowrap', task.kind === 'refill' || task.saved ? num(task.saved) : '-'));

      var tdErr = el('td');
      if (task.last_error) append(tdErr, el('div', 'adm-error-text', shortText(task.last_error, 220)));
      else if (task.error_code) append(tdErr, el('div', 'adm-error-text', task.error_code));
      else if (task.reason) append(tdErr, el('div', 'adm-cell-sub', task.reason));
      else if (task.saved > 0) append(tdErr, el('div', 'adm-ok-text', 'saved ' + num(task.saved)));
      else append(tdErr, el('span', 'adm-muted', task.status === 'done' ? 'no new items' : '-'));
      if (task.eta_job && task.eta_job.error && task.eta_job.error !== task.last_error) {
        append(tdErr, el('div', 'adm-cell-sub adm-error-text', shortText(task.eta_job.error, 120)));
      }
      tr.appendChild(tdErr);

      var tdUpd = el('td', 'adm-cell-nowrap');
      append(tdUpd, el('div', '', when(task.updated_at)), el('div', 'adm-cell-sub', task.idle_sec !== null && task.idle_sec !== undefined ? age(task.idle_sec) + ' ago' : ''));
      tr.appendChild(tdUpd);

      var tdDetails = el('td', 'adm-cell-nowrap');
      var btn = el('button', 'adm-linkbtn', 'Details');
      btn.type = 'button';
      btn.setAttribute('aria-expanded', 'false');
      btn.addEventListener('click', function () {
        var next = tr.nextSibling;
        if (next && next.classList && next.classList.contains('adm-row-detail')) {
          next.parentNode.removeChild(next);
          btn.textContent = 'Details';
          btn.setAttribute('aria-expanded', 'false');
        } else {
          tr.parentNode.insertBefore(buildTaskDetailRow(task), tr.nextSibling);
          btn.textContent = 'Hide';
          btn.setAttribute('aria-expanded', 'true');
        }
      });
      tdDetails.appendChild(btn);
      tr.appendChild(tdDetails);
      tbody.appendChild(tr);
    });
    if (!shown) emptyRow(tbody, 8, tasks.length ? 'No tasks match these filters.' : 'No catalog tasks recorded yet.');
    $('tasksCount').textContent = 'Showing ' + shown + ' of ' + tasks.length + ' tasks. Change filters to narrow the list.';
    $('tasksSummary').textContent = 'Newest ' + tasks.length + ' catalog tasks with results and errors. Open Details for the raw payload.';
  }

  // -- Failures and reports --------------------------------------------------
  function renderFailures(data) {
    var host = $('failuresList');
    clear(host);
    var failures = Array.isArray(data.failures) ? data.failures : [];
    var total7d = 0;
    failures.forEach(function (f) { total7d += Number(f.total) || 0; });
    if (!failures.length) {
      host.appendChild(el('div', 'adm-list-empty', 'No failed tasks in the last 7 days.'));
    } else {
      failures.forEach(function (f) {
        var item = el('div', 'adm-list-item');
        var top = el('div', 'adm-list-top');
        var left = el('div');
        append(left, el('span', 'adm-list-title', f.error_code || 'unknown'), document.createTextNode(' '), badge(f.kind || 'task', ''));
        var right = el('div', 'adm-chips');
        append(right, chip('total', num(f.total), 'is-bad'), chip('24h', num(f.count_24h), f.count_24h ? 'is-warn' : ''));
        append(top, left, right);
        append(item, top);
        if (f.sample_error) append(item, el('div', 'adm-list-meta adm-error-text', shortText(f.sample_error, 260)));
        append(item, el('div', 'adm-list-meta', 'Last at ' + when(f.last_at)));
        host.appendChild(item);
      });
    }

    var reports = data.reports || {};
    var counts = reports.counts || {};
    var repair = reports.repair || {};
    $('reportsSummary').textContent = 'Open ' + num(counts.open) + ' | fixed 24h ' + num(repair.fixed_24h)
      + ' | retired 24h ' + num(repair.retired_24h) + ' | dismissed 24h ' + num(repair.dismissed_24h);
    var rHost = $('reportsList');
    clear(rHost);
    var open = Array.isArray(reports.recent_open) ? reports.recent_open : [];
    if (!open.length) {
      rHost.appendChild(el('div', 'adm-list-empty', 'No open item reports.'));
    } else {
      open.forEach(function (r) {
        var item = el('div', 'adm-list-item');
        var top = el('div', 'adm-list-top');
        append(top, badge(r.reason_code || 'report', 'is-warn'), el('span', 'adm-muted', 'item #' + num(r.item_id) + ' | ' + when(r.created_at)));
        append(item, top, el('div', 'adm-list-title', shortText(r.stem, 160)));
        if (r.note) append(item, el('div', 'adm-list-meta', shortText(r.note, 200)));
        rHost.appendChild(item);
      });
    }
    var resolved = Array.isArray(reports.recent_resolved) ? reports.recent_resolved : [];
    if (resolved.length) {
      rHost.appendChild(el('div', 'adm-list-empty', 'Recent automatic repairs'));
      resolved.forEach(function (r) {
        var item = el('div', 'adm-list-item');
        var top = el('div', 'adm-list-top');
        var action = r.action || r.resolution || r.status || 'resolved';
        var kind = action === 'fixed' ? 'is-ok' : (action === 'repair_failed' ? 'is-warn' : '');
        append(top, badge(action, kind), el('span', 'adm-muted', 'item #' + num(r.item_id) + ' | ' + (r.reason_code || 'report') + ' | ' + when(r.resolved_at || r.created_at)));
        append(item, top, el('div', 'adm-list-title', shortText(r.stem, 160)));
        if (r.summary) append(item, el('div', 'adm-list-meta', shortText(r.summary, 240)));
        rHost.appendChild(item);
      });
    }

    var navCount = $('navFailCount');
    var alertCount = total7d + (Number(counts.open) || 0);
    navCount.hidden = alertCount <= 0;
    navCount.textContent = String(alertCount);
    navCount.classList.toggle('is-alert', alertCount > 0);
  }

  // -- News ------------------------------------------------------------------
  function renderNews(data) {
    var host = $('newsGrid');
    clear(host);
    var news = data.news || {};
    var card1 = el('div', 'adm-card');
    var head = el('div', 'adm-card-head');
    append(head, el('h3', '', 'Edition ' + (news.date || '-')),
      badge(news.enabled ? (news.fresh_today ? 'Fresh today' : 'Not refreshed') : 'Disabled',
        news.enabled ? (news.fresh_today ? 'is-ok' : 'is-warn') : ''));
    card1.appendChild(head);
    append(card1, el('p', 'adm-card-copy',
      news.enabled ? 'Daily current affairs documents are fetched from allowlisted news sources and turned into grounded refills.'
        : 'ZIVO_CATALOG_NEWS is off, so no daily current affairs refresh is planned.'));

    var facts = el('div', 'adm-facts');
    append(facts,
      fact('Active news docs', num(news.active_docs)),
      fact("Today's news docs", num(news.today_docs)),
      fact('Latest source date', news.latest_date || '-'),
      fact('Approved items', num(news.approved_items) + ' (' + num(news.today_items) + " today's)"),
      fact('Last refresh task', news.last_status ? (news.last_status + ' at ' + when(news.last_updated)) : 'No task yet', true));
    card1.appendChild(facts);
    var task = news.last_task || null;
    if (task && task.last_error) {
      append(card1, el('p', 'adm-progress-caption adm-error-text', 'Last refresh error: ' + shortText(task.last_error, 240)));
    }
    if (task) {
      var chips = el('div', 'adm-chips adm-gap-small');
      append(chips, chip('saved', num(task.saved)), chip('attempts', num(task.attempts) + '/' + num(task.max_attempts)));
      if (task.error_code) append(chips, chip('code', task.error_code, 'is-warn'));
      card1.appendChild(chips);
    }
    host.appendChild(card1);

    var card2 = el('div', 'adm-card');
    var head2 = el('div', 'adm-card-head');
    append(head2, el('h3', '', 'Active source articles'), el('span', 'adm-muted', num((news.docs || []).length) + ' shown'));
    card2.appendChild(head2);
    var docs = Array.isArray(news.docs) ? news.docs : [];
    if (!docs.length) {
      card2.appendChild(el('div', 'adm-list-empty', 'No active current affairs source documents yet.'));
    } else {
      var list = el('div', 'adm-doc-list');
      docs.forEach(function (doc) {
        var item = el('div', 'adm-doc-item');
        if (safeLink(doc.url)) {
          var a = el('a', '', doc.title || doc.slug || doc.url);
          a.href = doc.url;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          item.appendChild(a);
        } else {
          item.appendChild(el('div', '', doc.title || doc.slug || 'Untitled source'));
        }
        var meta = [doc.site, doc.date, doc.updated_at ? 'synced ' + when(doc.updated_at) : ''].filter(Boolean).join(' | ');
        append(item, el('div', 'adm-doc-meta', meta));
        list.appendChild(item);
      });
      card2.appendChild(list);
    }
    host.appendChild(card2);
  }

  // -- Pipelines, schedule, config ------------------------------------------
  function detailSummary(detail) {
    if (!detail || typeof detail !== 'object') return 'no detail';
    var keys = ['submitted', 'queued', 'refill_enqueued', 'news_enqueued', 'tasks_failed', 'reconciled', 'events',
      'refill_paused', 'news_paused', 'task_id', 'topic_id', 'saved', 'reason', 'mode'];
    var bits = [];
    keys.forEach(function (key) {
      if (!(key in detail)) return;
      var value = detail[key];
      if (value === '' || value === null || value === undefined) return;
      if (typeof value === 'number' && value === 0 && ['submitted', 'queued', 'refill_enqueued', 'news_enqueued', 'tasks_failed', 'reconciled', 'events'].indexOf(key) >= 0) return;
      bits.push(key + '=' + shortText(String(value), 70));
    });
    if (!bits.length) {
      var compact = [];
      Object.keys(detail).slice(0, 6).forEach(function (key) {
        var val = detail[key];
        if (val === null || val === undefined || val === '') return;
        compact.push(key + '=' + shortText(typeof val === 'object' ? JSON.stringify(val) : String(val), 60));
      });
      bits = compact;
    }
    return bits.length ? bits.slice(0, 7).join(' | ') : 'no detail';
  }

  function renderPipelines(data) {
    var host = $('pipelinesGrid');
    clear(host);

    var card1 = el('div', 'adm-card');
    var head1 = el('div', 'adm-card-head');
    append(head1, el('h3', '', 'Heartbeats and schedule'), el('span', 'adm-muted', 'ops tick runs every 2 minutes'));
    card1.appendChild(head1);
    var list = el('div', 'adm-pipe-list');
    var pipelines = Array.isArray(data.pipelines) ? data.pipelines : [];
    if (!pipelines.length) {
      list.appendChild(el('div', 'adm-list-empty', 'No pipeline heartbeats recorded yet.'));
    } else {
      pipelines.forEach(function (p) {
        var dotClass = p.stale ? 'is-bad' : 'is-ok';
        var row = el('div', 'adm-pipe');
        var left = el('div');
        append(left, el('div', 'adm-pipe-name', p.pipeline),
          el('div', 'adm-pipe-age', p.last_ok_at ? 'last ok ' + age(p.age_sec) + ' ago (' + when(p.last_ok_at) + ')' : 'never reported'),
          el('div', 'adm-pipe-detail', detailSummary(p.detail)));
        var right = el('div');
        right.appendChild(badge(p.stale ? 'stale' : 'fresh', p.stale ? 'is-bad' : 'is-ok'));
        append(row, el('span', 'adm-dot ' + dotClass), left, right);
        list.appendChild(row);
      });
    }
    card1.appendChild(list);

    append(card1, el('h4', 'adm-subhead', 'Catalog scheduler row'));
    var sched = data.schedule;
    if (!sched) {
      card1.appendChild(el('div', 'adm-list-empty', 'No zivo.catalog.ops schedule row found in public.eta_schedules.'));
    } else {
      var sRow = el('div', 'adm-pipe');
      var dot = el('span', 'adm-dot ' + (sched.overdue || sched.is_orphaned || !sched.enabled || sched.last_error ? 'is-bad' : 'is-ok'));
      var sLeft = el('div');
      var nextIn = sched.overdue_sec !== null && sched.overdue_sec !== undefined ? -Number(sched.overdue_sec) : null;
      var nextRunText = sched.next_run_at ? when(sched.next_run_at) : '-';
      if (nextIn !== null && nextIn > 0) nextRunText += ' (in ' + age(nextIn) + ')';
      append(sLeft, el('div', 'adm-pipe-name', sched.schedule_key),
        el('div', 'adm-pipe-age',
          'last run ' + (sched.last_run_at ? when(sched.last_run_at) : 'never') + ' | next run ' + nextRunText +
          (sched.overdue ? ' | overdue ' + age(sched.overdue_sec) : '')),
        el('div', 'adm-pipe-detail' + (sched.last_error ? ' adm-error-text' : ''),
          'enabled=' + sched.enabled + ' | orphaned=' + sched.is_orphaned + (sched.last_error ? ' | error: ' + shortText(sched.last_error, 180) : '')));
      var sRight = el('div');
      sRight.appendChild(badge(sched.overdue ? 'overdue' : (sched.enabled && !sched.is_orphaned ? 'scheduled' : 'disabled'),
        sched.overdue ? 'is-bad' : (sched.enabled && !sched.is_orphaned ? 'is-ok' : 'is-warn')));
      append(sRow, dot, sLeft, sRight);
      card1.appendChild(sRow);
    }
    host.appendChild(card1);

    var card2 = el('div', 'adm-card');
    var head2 = el('div', 'adm-card-head');
    append(head2, el('h3', '', 'Tuning and feature flags'), el('span', 'adm-muted', 'Environment as seen by this web process'));
    card2.appendChild(head2);
    var c = data.config || {};
    var flagChips = el('div', 'adm-chips');
    append(flagChips,
      chip('Prep', c.prep_enabled ? 'on' : 'off', c.prep_enabled ? 'is-ok' : 'is-bad'),
      chip('Catalog agent', c.supply_enabled ? 'on' : 'off', c.supply_enabled ? 'is-ok' : 'is-bad'),
      chip('News refresh', c.news_enabled ? 'on' : 'off', c.news_enabled ? 'is-ok' : 'is-warn'));
    card2.appendChild(flagChips);
    var facts = el('div', 'adm-facts');
    append(facts,
      fact('Target per topic', num(c.target_pool)),
      fact('Items per task (batch)', num(c.batch)),
      fact('New tasks per tick', num(c.per_tick) + ' every ' + num(c.eta_tick_minutes) + ' min'),
      fact('Daily task cap', num(c.daily_cap)),
      fact('Max active tasks', num(c.max_active)),
      fact('Cooldown after failure', num(c.cooldown_sec) + 's'),
      fact('Retry base delay', num(c.retry_base_sec) + 's (exponential)'),
      fact('Stale running reclaim', num(c.stale_running_sec) + 's'),
      fact('Breaker threshold', num(c.breaker_fails) + ' failures in ' + num(c.breaker_window_sec) + 's'),
      fact('News refresh limits', num(c.news_max_docs) + ' docs | max age ' + num(c.news_max_age_days) + 'd'),
      fact('News retry cooldown', num(c.news_retry_cooldown_sec) + 's', true));
    card2.appendChild(facts);
    host.appendChild(card2);
  }

  // -- ETA jobs --------------------------------------------------------------
  function etaCountText(counts) {
    var totals = {};
    var names = counts || {};
    Object.keys(names).forEach(function (name) {
      var st = names[name] || {};
      Object.keys(st).forEach(function (status) {
        totals[status] = (totals[status] || 0) + Number(st[status] || 0);
      });
    });
    var keys = Object.keys(totals).sort();
    if (!keys.length) return 'no jobs in the last 24h';
    return '24h: ' + keys.map(function (k) { return k + ' ' + num(totals[k]); }).join(', ');
  }

  function etaNameCell(job) {
    var td = el('td');
    var label = JOB_LABELS[job.name] || job.name || 'job';
    append(td, el('div', 'adm-cell-title', label), el('div', 'adm-cell-sub adm-mono', job.name + (job.dedupe_key ? ' | ' + shortText(job.dedupe_key, 42) : '')));
    return td;
  }

  function renderEta(data) {
    var eta = data.eta || {};
    var etaBody = $('etaBody');
    var recBody = $('etaRecentBody');
    clear(etaBody);
    clear(recBody);
    if (!eta.available) {
      emptyRow(etaBody, 7, 'ETA tables are unavailable right now.');
      emptyRow(recBody, 7, 'ETA tables are unavailable right now.');
      $('etaSummary').textContent = 'ETA tables unavailable';
      $('executionsCard').hidden = true;
      return;
    }
    var activeJobs = Array.isArray(eta.active_jobs) ? eta.active_jobs : [];
    $('etaSummary').textContent = num(eta.running) + ' running | ' + num(eta.queued) + ' queued | ' + etaCountText(eta.counts_24h);
    activeJobs.forEach(function (job) {
      var tr = el('tr');
      tr.appendChild(etaNameCell(job));
      tr.appendChild(el('td', 'adm-cell-nowrap', job.schema_name || 'public'));
      tr.appendChild(badgeCell(job.status, ETA_CLASS[job.status] || ''));
      tr.appendChild(el('td', 'adm-cell-nowrap', num(job.attempts) + ' / ' + num(job.max_attempts)));
      tr.appendChild(el('td', 'adm-cell-nowrap', age(job.age_sec)));
      var tdStage = el('td');
      append(tdStage, el('div', '', (job.progress ? num(job.progress) + '% ' : '') + (job.stage || '-')),
        el('div', 'adm-cell-sub', job.workload + ' | ' + job.priority));
      tr.appendChild(tdStage);
      tr.appendChild(el('td', job.error ? 'adm-error-text' : 'adm-muted', job.error ? shortText(job.error, 180) : '-'));
      etaBody.appendChild(tr);
    });
    if (!activeJobs.length) emptyRow(etaBody, 7, 'No active MCQ-related ETA jobs right now.');

    var recentJobs = Array.isArray(eta.recent_jobs) ? eta.recent_jobs : [];
    recentJobs.forEach(function (job) {
      var tr = el('tr');
      tr.appendChild(etaNameCell(job));
      tr.appendChild(el('td', 'adm-cell-nowrap', job.schema_name || 'public'));
      tr.appendChild(badgeCell(job.status, ETA_CLASS[job.status] || ''));
      tr.appendChild(el('td', 'adm-cell-nowrap', num(job.attempts) + ' / ' + num(job.max_attempts)));
      tr.appendChild(el('td', 'adm-cell-nowrap', age(job.age_sec)));
      tr.appendChild(el('td', 'adm-cell-nowrap', when(job.updated_at)));
      tr.appendChild(el('td', job.error ? 'adm-error-text' : 'adm-muted', job.error ? shortText(job.error, 180) : '-'));
      recBody.appendChild(tr);
    });
    if (!recentJobs.length) emptyRow(recBody, 7, 'No recent MCQ-related ETA jobs recorded.');

    var execCard = $('executionsCard');
    var execBody = $('executionsBody');
    clear(execBody);
    var activeExec = Array.isArray(eta.active_executions) ? eta.active_executions : [];
    var recentExec = Array.isArray(eta.recent_executions) ? eta.recent_executions : [];
    var seen = {};
    var runs = [];
    activeExec.concat(recentExec).forEach(function (run) {
      if (seen[run.id]) return;
      seen[run.id] = true;
      runs.push(run);
    });
    execCard.hidden = !runs.length;
    if (runs.length) {
      $('executionsSummary').textContent = num(activeExec.length) + ' active | ' + num(recentExec.length) + ' recent';
      runs.slice(0, 20).forEach(function (run) {
        var tr = el('tr');
        var tdName = el('td');
        append(tdName, el('div', 'adm-cell-title', run.name), el('div', 'adm-cell-sub', run.mode + ' | updated ' + when(run.updated_at)));
        tr.appendChild(tdName);
        tr.appendChild(el('td', 'adm-cell-nowrap', run.schema_name || 'public'));
        tr.appendChild(badgeCell(run.status, ETA_CLASS[run.status] || (run.status === 'partial_failed' ? 'is-warn' : '')));
        var tdJobs = el('td');
        append(tdJobs, el('div', '', num(run.succeeded_jobs) + ' / ' + num(run.total_jobs) + ' done'),
          el('div', 'adm-cell-sub', 'run ' + num(run.running_jobs) + ' | queue ' + num(run.queued_jobs) + ' | failed ' + num(run.failed_jobs)));
        tr.appendChild(tdJobs);
        tr.appendChild(el('td', 'adm-cell-nowrap', age(run.age_sec)));
        tr.appendChild(el('td', run.error ? 'adm-error-text' : 'adm-muted', run.error ? shortText(run.error, 180) : '-'));
        execBody.appendChild(tr);
      });
    }
  }

  // -- Orchestration ---------------------------------------------------------
  function renderAll(data) {
    renderStatus(data);
    renderKpis(data);
    renderIssues(data);
    renderProgress(data);
    renderTopics(data);
    renderActive(data);
    renderTasks(data);
    renderFailures(data);
    renderNews(data);
    renderPipelines(data);
    renderEta(data);
    var stamp = new Date();
    $('updatedAt').textContent = 'Updated ' + (isNaN(stamp.getTime()) ? '-' : stamp.toLocaleTimeString());
    if (data.generated_at) $('updatedAt').title = 'Snapshot generated at ' + clock(data.generated_at);
    $('footElapsed').textContent = 'DB snapshot took ' + (Number(data.elapsed_ms) || 0) + ' ms' + (data.warnings && data.warnings.length ? ' | ' + data.warnings.join('; ') : '');
  }

  function setError(text) {
    var node = $('loadError');
    node.hidden = !text;
    node.textContent = text || '';
  }

  function refresh(manual) {
    if (state.loading) return;
    state.loading = true;
    var btn = $('refreshBtn');
    if (btn) btn.disabled = true;
    var seq = ++state.seq;
    fetch(STATUS_URL, { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } })
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) { return { status: res.status, body: body }; });
      })
      .then(function (res) {
        if (seq !== state.seq) return;
        var body = res.body || {};
        if (res.status === 401) {
          setError('Your session has expired. Reload the page to sign in again.');
          return;
        }
        if (res.status === 403) {
          setError('Owner workspace required. Sign in with the owner Google account to view this console.');
          return;
        }
        if (body && body.state) {
          state.data = body;
          state.lastOk = Date.now();
          renderAll(body);
          setError(body.ok === false ? ('Snapshot error: ' + (body.error || 'database read failed')) : '');
          return;
        }
        setError(body.error || ('Could not load MCQ status (HTTP ' + res.status + ').'));
      })
      .catch(function () {
        setError('Network error. Could not load MCQ status right now.' + (state.data ? ' Showing the last snapshot.' : ''));
      })
      .finally(function () {
        state.loading = false;
        if (btn) btn.disabled = false;
        if (manual) scheduleNext();
      });
  }

  function scheduleNext() {
    if (state.timer) { clearTimeout(state.timer); state.timer = 0; }
    if (!state.interval) return;
    state.timer = setTimeout(function () {
      state.timer = 0;
      if (!document.hidden) refresh(false);
      scheduleNext();
    }, state.interval * 1000);
  }

  function updateThemeButton() {
    var dark = document.documentElement.dataset.theme === 'dark';
    var btn = $('themeBtn');
    if (btn) btn.textContent = dark ? 'Light mode' : 'Dark mode';
  }

  function init() {
    $('refreshBtn').addEventListener('click', function () { refresh(true); });
    $('themeBtn').addEventListener('click', function () {
      var dark = document.documentElement.dataset.theme === 'dark';
      var next = dark ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem('zivo-theme', next); } catch (e) {}
      updateThemeButton();
    });
    $('autoSelect').addEventListener('change', function () {
      state.interval = Math.max(0, Number($('autoSelect').value) || 0);
      scheduleNext();
    });
    $('topicSearch').addEventListener('input', function () { if (state.data) renderTopics(state.data); });
    $('topicFilter').addEventListener('change', function () { if (state.data) renderTopics(state.data); });
    $('taskSearch').addEventListener('input', function () { if (state.data) renderTasks(state.data); });
    $('taskStatus').addEventListener('change', function () { if (state.data) renderTasks(state.data); });
    $('taskKind').addEventListener('change', function () { if (state.data) renderTasks(state.data); });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && state.interval && Date.now() - state.lastOk > state.interval * 1000) refresh(false);
    });
    if ('IntersectionObserver' in window) {
      var links = Array.prototype.slice.call(document.querySelectorAll('.adm-nav a[data-nav]'));
      var byId = {};
      links.forEach(function (link) { byId[link.getAttribute('data-nav')] = link; });
      var obs = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          links.forEach(function (link) { link.classList.remove('is-active'); });
          var active = byId[entry.target.id];
          if (active) active.classList.add('is-active');
        });
      }, { rootMargin: '-15% 0px -70% 0px', threshold: 0 });
      Object.keys(byId).forEach(function (id) {
        var sec = document.getElementById(id);
        if (sec) obs.observe(sec);
      });
    }
    state.interval = Math.max(0, Number($('autoSelect').value) || 0);
    updateThemeButton();
    refresh(true);
  }

  // Exposed for QA scripts.
  window.ZivoMcqAdmin = {
    __installed: true,
    refresh: function () { refresh(true); },
    state: function () { return state.data; }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
