/* Zivo learning practice extras: One-Step Board, Fading Ladder, Rung Ladder.
   Additive module loaded after learning_chat.js. Degrades silently when core is absent. */
(function () {
  'use strict';
  var ZL = window.ZivoLearning;
  if (!ZL || ZL.__zlPracticeInstalled) return;
  ZL.__zlPracticeInstalled = true;

  function api(a, p) { try { return ZL.api(a, p || {}); } catch (e) { return Promise.resolve({}); } }
  function toast(msg) { try { if (ZL.toast) ZL.toast(msg); } catch (e) {} }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function btn(label, cls, onClick, attrs) {
    var b = el('button', cls || 'zl-btn', label);
    b.type = 'button';
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === 'ariaLabel') b.setAttribute('aria-label', attrs[k]);
      else if (k === 'disabled') b.disabled = !!attrs[k];
      else b.setAttribute(k, attrs[k]);
    });
    if (onClick) b.addEventListener('click', function (ev) {
      try { onClick(ev, b); } catch (e) {}
    });
    return b;
  }
  function safe(s, max) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim().slice(0, max || 240); }
  function modal(title, kicker, body, wide) {
    if (!ZL.openModal) return null;
    return ZL.openModal({ title: title, kicker: kicker || '', body: body, wide: !!wide });
  }
  function rowId(row) { return (row && row.dataset && row.dataset.messageId) ? row.dataset.messageId : undefined; }
  function rowProblem(row, lesson) {
    if (lesson && lesson.board && lesson.board.problem) return safe(lesson.board.problem, 600);
    if (lesson && lesson.objective) return safe(lesson.objective, 240);
    var t = row && row._replyText ? String(row._replyText) : '';
    if (!t && row) { var tx = row.querySelector('.ai-text'); t = tx ? tx.textContent : ''; }
    return safe(t, 280) || 'this idea';
  }
  function lessonFor(row) {
    try {
      if (ZL.lessonForRow) {
        var l = ZL.lessonForRow(row);
        if (l) return l;
      }
      if (row && row._zlLesson) return row._zlLesson;
      if (row && row._zlOpts && row._zlOpts.lesson) return row._zlOpts.lesson;
    } catch (e) {}
    return null;
  }
  function normArr(v) { return Array.isArray(v) ? v : []; }

  /* ---------------- One-Step Board ---------------- */
  function stepExpected(lesson, index, problem) {
    var l = lesson || {};
    if (l.board && normArr(l.board.steps)[index] && l.board.steps[index].answer) return l.board.steps[index].answer;
    if (index === 0 && l.cloze && l.cloze.answer) return l.cloze.answer;
    if (l.fading && l.fading.last_step && l.fading.last_step.answer && index === 0) return l.fading.last_step.answer;
    return '';
  }
  function stepAccept(lesson, index) {
    var l = lesson || {};
    if (l.board && normArr(l.board.steps)[index] && normArr(l.board.steps[index].accept).length) return l.board.steps[index].accept;
    if (l.fading && l.fading.last_step && normArr(l.fading.last_step.accept).length && index === 0) return l.fading.last_step.accept;
    if (l.cloze && normArr(l.cloze.accept).length && index === 0) return l.cloze.accept;
    return undefined;
  }

  function openStepBoard(row, lesson) {
    var problem = rowProblem(row, lesson);
    var accepted = [];
    var index = 0;
    var hints = normArr(lesson && lesson.hints).filter(Boolean);
    var hintIdx = 0;

    var wrap = el('div', 'zl-form zl-practice-board');
    var sub = el('p', 'zl-card-text', 'One step at a time. Zivo checks just your next move before you continue.');
    wrap.appendChild(sub);
    var pinned = el('div', 'zl-practice-problem');
    pinned.appendChild(el('span', 'zl-kicker', 'Problem'));
    pinned.appendChild(el('p', 'zl-practice-problem-text', problem));
    wrap.appendChild(pinned);
    var prevList = el('ol', 'zl-practice-steps');
    wrap.appendChild(prevList);
    var slot = el('div', 'zl-practice-slot');
    var slotKicker = el('div', 'zl-kicker', 'Your first move');
    var ta = el('textarea', 'zl-textarea');
    ta.rows = 2;
    ta.placeholder = 'Write your first move here...';
    ta.setAttribute('aria-label', 'Your next step in the one-step board');
    slot.appendChild(slotKicker);
    slot.appendChild(ta);
    wrap.appendChild(slot);
    var feedback = el('div', 'zl-card-feedback zl-practice-feedback');
    feedback.setAttribute('aria-live', 'polite');
    wrap.appendChild(feedback);
    var actions = el('div', 'zl-actions-row');
    var checkBtn = btn('Check step', 'zl-btn is-primary is-sm', function (ev, b) {
      var step = ta.value.trim();
      if (!step) { ta.focus(); return; }
      b.disabled = true;
      var payload = {
        problem: problem, step: step, previous: accepted.slice(), current_index: index,
        message_id: rowId(row), lesson: lesson || undefined
      };
      var exp = stepExpected(lesson, index, problem);
      if (exp) payload.expected = exp;
      var acc = stepAccept(lesson, index);
      if (acc) payload.accept = acc;
      api('step_check', payload).then(function (d) {
        b.disabled = false;
        var r = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
        if (d && d.ok === false) { feedback.textContent = safe(d.error || 'Could not check that step.', 240); return; }
        var ok = r.accepted === true || r.correct === true;
        feedback.textContent = '';
        var line = r.feedback || (ok ? 'That step fits.' : 'Not quite yet. Name the rule you will use, then try again.');
        feedback.appendChild(el('strong', 'zl-practice-verdict ' + (ok ? 'zl-ok' : 'zl-bad'), (ok ? 'Step accepted. ' : 'Not yet. ') + safe(line, 240)));
        if (r.why) feedback.appendChild(el('p', 'zl-practice-why', 'Why: ' + safe(r.why, 240)));
        if (ok) {
          accepted.push(step);
          index += 1;
          renderSteps();
          ta.value = '';
          ta.placeholder = 'Write the next step...';
          slotKicker.textContent = 'Step ' + (index + 1);
          if (lesson && lesson.transfer && lesson.transfer.question && index >= 2) {
            var twinWrap = el('div', 'zl-practice-twin');
            twinWrap.appendChild(el('p', 'zl-card-text', 'Same idea, new place: ' + safe(lesson.transfer.question, 200)));
            twinWrap.appendChild(btn('Try the twin problem', 'zl-btn is-sm', function () {
              if (modalCtx) modalCtx.close();
              try { ZL.ask(lesson.transfer.question); } catch (e) {}
            }));
            if (!wrap.querySelector('.zl-practice-twin')) wrap.appendChild(twinWrap);
          }
        }
      }).catch(function () {
        b.disabled = false;
        feedback.textContent = '';
        feedback.appendChild(el('strong', 'zl-practice-verdict zl-bad', 'Could not reach Zivo to check that step. Press Check step to retry.'));
      });
    });
    actions.appendChild(checkBtn);
    var hintBtn = btn('Hint', 'zl-btn is-sm', function () {
      var h = hints[hintIdx] || (hints.length ? hints[hints.length - 1] : 'Write down what you know and the one thing you need to find.');
      hintIdx = Math.min(hints.length - 1, hintIdx + 1);
      feedback.textContent = '';
      feedback.appendChild(el('p', 'zl-practice-why', 'Hint: ' + safe(h, 240)));
    });
    actions.appendChild(hintBtn);
    var moreHints = buttonFromPrimary(row, 'Hint');
    if (moreHints) actions.appendChild(btn('Full ladder', 'zl-btn is-sm', function () {
      if (modalCtx) modalCtx.close();
      moreHints.click();
    }));
    actions.appendChild(btn('Close', 'zl-btn is-sm', function () { if (modalCtx) modalCtx.close(); }));
    wrap.appendChild(actions);
    function renderSteps() {
      prevList.textContent = '';
      accepted.forEach(function (s, i) {
        var li = el('li', 'zl-practice-step');
        li.appendChild(el('span', 'zl-practice-step-n', 'Step ' + (i + 1)));
        li.appendChild(el('span', 'zl-practice-step-text', s));
        li.appendChild(el('span', 'zl-practice-tick', 'Done'));
        prevList.appendChild(li);
      });
    }
    var modalCtx = modal('One-Step Board', 'You solve, I check one step at a time', wrap, true);
    try { ta.focus(); } catch (e) {}
  }
  function buttonFromPrimary(row, label) {
    if (!row) return null;
    var list = row.querySelectorAll('.zl-primary-btn');
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].textContent || '').trim().toLowerCase() === label.toLowerCase()) return list[i];
    }
    return null;
  }

  /* ---------------- Fading Ladder ---------------- */
  function fadingData(row, lesson) {
    var l = lesson || {};
    var fd = (l.fading && typeof l.fading === 'object') ? l.fading : null;
    var example = fd && fd.example ? safe(fd.example, 600) : '';
    if (!example) {
      if (l.cloze && (l.cloze.before || l.cloze.answer)) example = safe((l.cloze.before || '') + (l.cloze.answer || '') + (l.cloze.after || ''), 600);
      if (!example) {
        var tx = row && row.querySelector ? row.querySelector('.ai-text') : null;
        example = safe(tx ? tx.textContent : (row && row._replyText) || '', 600) || 'This is the worked idea.';
      }
    }
    var last = fd && fd.last_step && typeof fd.last_step === 'object' ? fd.last_step : null;
    var prompt, expected, accept = [];
    if (last && last.prompt && last.answer) {
      prompt = safe(last.prompt, 240); expected = safe(last.answer, 240); accept = normArr(last.accept).slice(0, 8);
    } else if (l.cloze && l.cloze.answer) {
      prompt = 'Complete the last step: ' + safe(l.cloze.before || '', 200) + ' ___ ' + safe(l.cloze.after || '', 80);
      expected = l.cloze.answer; accept = normArr(l.cloze.accept).slice(0, 8);
    } else if (l.transfer && l.transfer.answer) {
      prompt = safe(l.transfer.question || 'Write the key step in your own words.', 240);
      expected = l.transfer.answer; accept = normArr(l.transfer.key_points).slice(0, 6);
    } else if (l.remember && l.remember.answer) {
      prompt = safe(l.remember.question || 'Recall the key idea.', 240);
      expected = l.remember.answer; accept = normArr(l.remember.accept).slice(0, 6);
    } else {
      prompt = 'In one line, state the main idea of this reply.';
      expected = (l.objective ? safe(l.objective, 240) : '');
      if (!expected) return null;
    }
    var solo = fd && fd.solo ? safe(fd.solo, 240)
      : (l.transfer && l.transfer.question ? safe(l.transfer.question, 240)
        : (l.teach_back && l.teach_back.prompt ? safe(l.teach_back.prompt, 240)
          : 'Explain the whole idea again without looking, in your own words.'));
    var soloAnswer = l.transfer && l.transfer.answer ? safe(l.transfer.answer, 400) : '';
    return { example: example, prompt: prompt, expected: expected, accept: accept, solo: solo, soloAnswer: soloAnswer };
  }

  function openFading(row, lesson) {
    var data = fadingData(row, lesson);
    if (!data) { toast('This reply has no worked idea to fade yet. Ask for an example first.'); return; }
    var rung = 0; // 0 = I do, 1 = We do, 2 = You do
    var wrap = el('div', 'zl-form zl-practice-fading');
    var track = el('div', 'zl-practice-track');
    ['I do', 'We do', 'You do'].forEach(function (label, i) { track.appendChild(el('span', 'zl-practice-rung' + (i === 0 ? ' is-current' : ''), label)); });
    wrap.appendChild(track);
    var stage = el('div', 'zl-practice-stage');
    wrap.appendChild(stage);
    var foot = el('div', 'zl-actions-row');
    wrap.appendChild(foot);
    var modalCtx = modal('Fading Ladder', 'I do, we do, you do', wrap, true);
    function paintTrack() {
      var items = track.querySelectorAll('.zl-practice-rung');
      for (var i = 0; i < items.length; i++) {
        items[i].classList.toggle('is-current', i === rung);
        items[i].classList.toggle('is-done', i < rung);
      }
    }
    function show() {
      paintTrack();
      stage.textContent = '';
      foot.textContent = '';
      if (rung === 0) {
        stage.appendChild(el('div', 'zl-kicker', 'I do: the worked example'));
        var ex = el('div', 'zl-practice-example');
        ex.appendChild(el('p', 'zl-card-text', data.example));
        stage.appendChild(ex);
        foot.appendChild(btn('Next: we do it together', 'zl-btn is-primary is-sm', function () { rung = 1; show(); }));
      } else if (rung === 1) {
        stage.appendChild(el('div', 'zl-kicker', 'We do: you supply the last step'));
        stage.appendChild(el('p', 'zl-practice-prompt', data.prompt));
        var inp = el('input', 'zl-input');
        inp.type = 'text';
        inp.placeholder = 'Your last step...';
        inp.setAttribute('aria-label', 'Your last step in the fading ladder');
        stage.appendChild(inp);
        var fb = el('div', 'zl-card-feedback');
        fb.setAttribute('aria-live', 'polite');
        stage.appendChild(fb);
        flatInputs(inp, foot);
        foot.appendChild(btn('Check my step', 'zl-btn is-primary is-sm', function (ev, b) {
          var answer = inp.value.trim();
          if (!answer) { inp.focus(); return; }
          b.disabled = true;
          api('fading_check', { message_id: rowId(row), answer: answer, expected: data.expected, accept: data.accept && data.accept.length ? data.accept : undefined }).then(function (d) {
            b.disabled = false;
            if (d && d.ok === false) { fb.textContent = safe(d.error || 'Could not check that yet.', 200); return; }
            var ok = d && (d.correct === true || d.result && d.result.correct === true);
            fb.textContent = '';
            fb.appendChild(el('strong', 'zl-practice-verdict ' + (ok ? 'zl-ok' : 'zl-bad'), ok ? 'Yes. You completed the last step.' : 'Not yet. ' + safe((d && d.feedback) || 'Check the worked example and try the last step again.', 200)));
            if (ok) { rung = 2; setTimeout(show, 450); }
            else {
              if (!foot.querySelector('.zl-practice-back')) {
                foot.insertBefore(btn('Back to worked example', 'zl-btn is-sm zl-practice-back', function () { rung = 0; show(); }), foot.firstChild);
              }
            }
          }).catch(function () {
            b.disabled = false;
            fb.textContent = '';
            fb.appendChild(el('strong', 'zl-practice-verdict zl-bad', 'Could not reach Zivo to check that step. Press Check my step to retry.'));
          });
        }));
        foot.appendChild(btn('Show worked example again', 'zl-btn is-sm', function () { rung = 0; show(); }));
      } else {
        stage.appendChild(el('div', 'zl-kicker', 'You do: on your own'));
        stage.appendChild(el('p', 'zl-practice-prompt', data.solo));
        if (data.soloAnswer) {
          var ansWrap = el('div', 'zl-practice-model');
          var showBtn = btn('Reveal model answer', 'zl-btn is-sm', function () {
            ansWrap.textContent = '';
            ansWrap.appendChild(el('p', 'zl-card-text', data.soloAnswer));
            showBtn.disabled = true;
          });
          stage.appendChild(ansWrap);
          foot.appendChild(showBtn);
        }
        foot.appendChild(btn('Answer this with Zivo', 'zl-btn is-primary is-sm', function () {
          if (modalCtx) modalCtx.close();
          try { ZL.ask(data.solo); } catch (e) {}
        }));
      }
      foot.appendChild(btn('Close', 'zl-btn is-sm', function () { if (modalCtx) modalCtx.close(); }));
    }
    show();
  }
  function flatInputs(inp, actionHost) {
    try {
      inp.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Enter' || ev.isComposing) return;
        ev.preventDefault();
        var scope = actionHost || inp.parentNode;
        var b = scope && scope.querySelector ? scope.querySelector('.zl-btn.is-primary') : null;
        if (b) b.click();
      });
    } catch (e) {}
  }

  /* ---------------- Rung Ladder ---------------- */
  function openRung(row, lesson) {
    var wrap = el('div', 'zl-form zl-practice-rung');
    var head = el('div', 'zl-practice-rung-head');
    var levelEl = el('span', 'zl-chip zl-chip-soft', 'Rung 1');
    var streakEl = el('span', 'zl-chip zl-chip-soft', 'Streak 0');
    var progEl = el('span', 'zl-practice-progress', '');
    head.appendChild(levelEl); head.appendChild(streakEl); head.appendChild(progEl);
    wrap.appendChild(head);
    var stage = el('div', 'zl-practice-stage');
    stage.appendChild(el('p', 'zl-card-text', 'Warming up the ladder...'));
    wrap.appendChild(stage);
    var modalCtx = modal('Rung Ladder', 'Answer one at a time; two in a row climbs a rung', wrap, true);

    var state = { level: 1, streak: 0, index: 0, total: 0, question: null };
    function paint(q) {
      levelEl.textContent = 'Rung ' + state.level;
      streakEl.textContent = 'Streak ' + state.streak;
      progEl.textContent = state.total ? ('Question ' + Math.min(state.total, state.index + 1) + ' of ' + state.total) : '';
    }
    function renderQuestion(q) {
      state.question = q || null;
      stage.textContent = '';
      if (!q || !q.prompt) { stage.appendChild(el('p', 'zl-card-text', 'No more questions right now.')); return; }
      paint(q);
      stage.appendChild(el('div', 'zl-kicker', 'Rung ' + state.level + ' check'));
      stage.appendChild(el('p', 'zl-practice-prompt', safe(q.prompt, 500)));
      if (q.topic) stage.appendChild(el('p', 'zl-session-meta', 'Topic: ' + safe(q.topic, 80)));
      var fb = el('div', 'zl-card-feedback');
      fb.setAttribute('aria-live', 'polite');
      stage.appendChild(fb);
      var options = normArr(q.options);
      if (options.length) {
        var list = el('div', 'zl-practice-options');
        options.forEach(function (opt, i) {
          var b = btn(String.fromCharCode(65 + i) + '. ' + safe(opt, 200), 'zl-btn zl-practice-opt', function () { submit(i, list); });
          b.dataset.optionIndex = String(i);
          list.appendChild(b);
        });
        stage.appendChild(list);
      } else {
        var inp = el('input', 'zl-input');
        inp.type = 'text';
        inp.placeholder = 'Your answer...';
        inp.setAttribute('aria-label', 'Answer for the rung ladder');
        var send = btn('Submit answer', 'zl-btn is-primary is-sm', function () { var v = inp.value.trim(); if (v) submit(v); });
        inp.addEventListener('keydown', function (ev) {
          if (ev.key !== 'Enter' || ev.isComposing) return;
          ev.preventDefault();
          var v = inp.value.trim();
          if (v) submit(v);
        });
        stage.appendChild(inp);
        stage.appendChild(send);
      }
      wrap.onkeydown = function (ev) {
        if (ev.defaultPrevented || ev.isComposing) return;
        var tag = (ev.target && ev.target.tagName) || '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        var nextBtn = stage.querySelector('.zl-practice-next-row .zl-btn.is-primary');
        if (ev.key === 'Enter' && nextBtn) { ev.preventDefault(); nextBtn.click(); return; }
        if (!options.length) return;
        var idx = parseAnswerIndexKey(ev.key);
        if (idx >= 0 && idx < options.length) {
          var bs = stage.querySelectorAll('.zl-practice-options .zl-btn');
          if (bs[idx] && !bs[idx].disabled) { ev.preventDefault(); bs[idx].click(); }
        }
      };
    }
    function parseAnswerIndexKey(key) {
      var k = String(key || '').toLowerCase();
      if (/^[1-4]$/.test(k)) return Number(k) - 1;
      if (/^[a-d]$/.test(k)) return k.charCodeAt(0) - 97;
      return -1;
    }
    function submit(answer, optionHost) {
      var q = state.question;
      if (!q) return;
      var optionButtons = optionHost ? Array.prototype.slice.call(optionHost.querySelectorAll('button')) : [];
      if (optionHost) {
        for (var i = 0; i < optionButtons.length; i++) optionButtons[i].disabled = true;
      }
      var reenable = function () {
        for (var j = 0; j < optionButtons.length; j++) optionButtons[j].disabled = false;
      };
      api('rung_answer', { index: state.index, answer: answer }).then(function (d) {
        var r = (d && d.result && typeof d.result === 'object') ? d.result : (d || {});
        if (d && d.ok === false) { reenable(); toast(safe(d.error || 'Could not check that answer.', 200)); return; }
        state.level = r.level || state.level;
        state.streak = r.streak || 0;
        state.index = r.index !== undefined ? r.index : state.index + 1;
        var fb = stage.querySelector('.zl-card-feedback');
        if (fb) {
          fb.textContent = '';
          var ok = r.correct === true;
          fb.appendChild(el('strong', 'zl-practice-verdict ' + (ok ? 'zl-ok' : 'zl-bad'), ok ? 'Correct. Rung ' + state.level + '.' : 'Missed this one. Rung ' + state.level + '.'));
          if (!ok && r.correct_answer) fb.appendChild(el('p', 'zl-practice-why', 'Answer: ' + safe(r.correct_answer, 200)));
          if (r.explanation) fb.appendChild(el('p', 'zl-practice-why', safe(r.explanation, 240)));
          if (!ok && r.micro_reteach) fb.appendChild(el('p', 'zl-practice-why', 'Quick re-teach: ' + safe(r.micro_reteach, 240)));
        }
        paint(state.question);
        var oldRow = stage.querySelector('.zl-practice-next-row');
        if (oldRow && oldRow.parentNode) oldRow.parentNode.removeChild(oldRow);
        var rowEl = el('div', 'zl-actions-row zl-practice-next-row');
        if (r.done || !r.next) {
          rowEl.appendChild(el('p', 'zl-card-text', 'Ladder complete. You held rung ' + state.level + ' with a streak of ' + state.streak + '.'));
          rowEl.appendChild(btn('Done', 'zl-btn is-primary is-sm', function () { if (modalCtx) modalCtx.close(); }));
        } else {
          rowEl.appendChild(btn('Next question', 'zl-btn is-primary is-sm', function () { renderQuestion(r.next); }));
        }
        for (var k = 0; k < optionButtons.length; k++) optionButtons[k].disabled = true;
        stage.appendChild(rowEl);
      }).catch(function () {
        reenable();
        var fb2 = stage.querySelector('.zl-card-feedback');
        if (fb2) {
          fb2.textContent = '';
          fb2.appendChild(el('strong', 'zl-practice-verdict zl-bad', 'Could not reach Zivo to check that answer. Pick an answer again to retry.'));
        }
      });
    }
    api('rung_start', { topic: '' }).then(function (d) {
      if (!d || d.ok === false) {
        stage.textContent = '';
        stage.appendChild(el('p', 'zl-card-text', 'Could not start a rung ladder yet. Add a lesson or a quick check first, then try again.'));
        return;
      }
      var r = (d && d.result && typeof d.result === 'object') ? d.result : d;
      state.level = r.level || 1;
      state.streak = r.streak || 0;
      state.index = r.index || 0;
      state.total = r.total || 0;
      renderQuestion(r.question || r.current);
    }).catch(function () {
      stage.textContent = '';
      stage.appendChild(el('p', 'zl-card-text', 'Could not reach Zivo to start a rung ladder yet. Close and try again in a moment.'));
    });
  }

  /* ---------------- Practice menu ---------------- */
  function openPracticeMenu(row, lesson) {
    var wrap = el('div', 'zl-form zl-practice-menu');
    wrap.appendChild(el('p', 'zl-card-text', 'Practice tools for this reply. Every answer is checked by Zivo and saved in this chat.'));
    var list = el('div', 'zl-practice-menu-list');
    var items = [
      ['One-Step Board', 'You solve; Zivo checks one step at a time.', function () { openStepBoard(row, lesson); }],
      ['Fading Ladder', 'I do, we do, you do: worked example, last step, solo.', function () { openFading(row, lesson); }],
      ['Rung Ladder', 'Adaptive quick checks; climb a rung every two in a row.', function () { openRung(row, lesson); }],
      ['Reset style autopilot', 'Clear the per-subject style statistics Zivo learned.', function () {
        api('autopilot_reset', {}).then(function (d) {
          if (d && d.ok === false) { toast(safe(d.error || 'Could not reset yet.', 200)); return; }
          toast('Style autopilot reset');
          try { if (ZL.refreshState) ZL.refreshState(); } catch (e) {}
        });
      }]
    ];
    items.forEach(function (it) {
      var b = btn(it[0] + ' - ' + it[1], 'zl-btn zl-practice-menu-item', function () { if (menuCtx) menuCtx.close(); it[2](); });
      b.style.display = 'block'; b.style.width = '100%'; b.style.textAlign = 'left'; b.style.marginBottom = '6px';
      list.appendChild(b);
    });
    wrap.appendChild(list);
    var rowActs = el('div', 'zl-actions-row');
    rowActs.appendChild(btn('Close', 'zl-btn is-sm', function () { if (menuCtx) menuCtx.close(); }));
    wrap.appendChild(rowActs);
    var menuCtx = modal('Practice', 'Step board, fading ladder, rung ladder', wrap, false);
  }

  function addPracticeButton(row) {
    if (!row || !row.classList || !row.classList.contains('ai')) return;
    var primary = row.querySelector('.zl-primary');
    if (!primary || primary.querySelector('.zl-practice-btn')) return;
    var more = primary.querySelector('.zl-more-btn');
    var b = btn('Practice', 'zl-primary-btn zl-practice-btn', function (ev) {
      openPracticeMenu(row, lessonFor(row));
    }, { ariaLabel: 'Open practice tools for this reply: one-step board, fading ladder, rung ladder' });
    if (more && more.parentNode === primary) primary.insertBefore(b, more);
    else primary.appendChild(b);
  }

  function scan() {
    try {
      var rows = document.querySelectorAll('#thread .msg.ai');
      for (var i = 0; i < rows.length; i++) addPracticeButton(rows[i]);
    } catch (e) {}
  }

  if (ZL.onReply) ZL.onReply(function (row) { addPracticeButton(row); });
  if (ZL.onState) ZL.onState(function () { setTimeout(scan, 30); });
  try {
    var mo = new MutationObserver(function () { setTimeout(scan, 40); });
    var th = document.getElementById('thread'); if (th) mo.observe(th, { childList: true });
    setTimeout(scan, 600);
    setInterval(scan, 2000);
  } catch (e) {}

  ZL.openStepBoard = openStepBoard;
  ZL.openFadingLadder = openFading;
  ZL.openRungLadder = openRung;
  ZL.openPracticeMenu = openPracticeMenu;
})();
