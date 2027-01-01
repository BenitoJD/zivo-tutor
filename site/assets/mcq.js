/* Zivo public MCQ explainer self-check: progressive enhancement only.
   The answer and full explanation are always present in the static HTML. */
(function () {
  'use strict';

  function initCard(card) {
    if (!card || card.getAttribute('data-mcq-ready') === '1') return;
    card.setAttribute('data-mcq-ready', '1');
    var kind = card.getAttribute('data-answer-kind') || 'single';
    var answer = parseInt(card.getAttribute('data-answer') || '0', 10);
    var correctIndices = [];
    if (kind === 'multi') {
      try { correctIndices = JSON.parse(card.getAttribute('data-correct-indices') || '[]'); } catch (e) { correctIndices = []; }
      if (!Array.isArray(correctIndices)) correctIndices = [];
      correctIndices = correctIndices.map(function (n) { return parseInt(n, 10); }).filter(function (n) { return !isNaN(n); });
    } else if (kind === 'single') {
      if (isNaN(answer) || answer < 0 || answer > 4) answer = 0;
      correctIndices = [answer];
    }
    var correctValue = parseFloat(card.getAttribute('data-correct-value') || 'NaN');
    var tolerance = parseFloat(card.getAttribute('data-tolerance') || '0');
    if (isNaN(tolerance) || tolerance < 0) tolerance = 0;
    var correctLetter = card.getAttribute('data-correct-letter') || '';
    var correctText = card.getAttribute('data-correct-text') || '';
    var core = card.getAttribute('data-core') || '';
    var buttons = card.querySelectorAll('.mcq-option');
    var checkBtn = card.querySelector('[data-mcq-check]');
    var numericInput = card.querySelector('[data-mcq-numeric]');
    var feedback = card.querySelector('.mcq-quiz-feedback');
    var hint = card.querySelector('.mcq-quiz-hint');

    function clearMarks() {
      for (var i = 0; i < buttons.length; i++) {
        buttons[i].classList.remove('is-correct', 'is-wrong', 'is-selected');
        buttons[i].setAttribute('aria-pressed', 'false');
      }
    }

    function showFeedback(isRight, isPartial) {
      if (!feedback) return;
      var text;
      if (isRight) text = 'Correct. ' + core;
      else if (isPartial) text = 'Partly correct. The correct answer is ' + correctLetter + ' - ' + correctText + '. ' + core;
      else text = 'Not quite. The correct answer is ' + correctLetter + ' - ' + correctText + '. ' + core;
      feedback.textContent = text;
      feedback.hidden = false;
      feedback.classList.toggle('is-correct', isRight);
      feedback.classList.toggle('is-wrong', !isRight);
      if (hint) hint.hidden = true;
    }

    function markAnswer(chosen) {
      var isSingle = kind === 'single';
      var chosenSet = {};
      if (isSingle) chosenSet[chosen] = true;
      else if (Array.isArray(chosen)) chosen.forEach(function (n) { chosenSet[n] = true; });
      var allCorrect = correctIndices.length > 0;
      var anyCorrect = false;
      for (var i = 0; i < buttons.length; i++) {
        var idx = parseInt(buttons[i].getAttribute('data-index') || '-1', 10);
        var isCorrect = correctIndices.indexOf(idx) !== -1;
        if (isCorrect) {
          buttons[i].classList.add('is-correct');
          buttons[i].setAttribute('aria-pressed', 'true');
        } else if (chosenSet[idx]) {
          buttons[i].classList.add('is-wrong');
          buttons[i].setAttribute('aria-pressed', 'true');
        }
        if (!isCorrect && chosenSet[idx]) allCorrect = false;
        if (isCorrect && chosenSet[idx]) anyCorrect = true;
      }
      return { correct: allCorrect && correctIndices.length === Object.keys(chosenSet).length,
               partial: anyCorrect && !allCorrect };
    }

    function chooseSingle(index, button) {
      clearMarks();
      var result = markAnswer(index);
      if (!result.correct && button) {
        button.classList.add('is-wrong');
        button.setAttribute('aria-pressed', 'true');
      }
      for (var i = 0; i < buttons.length; i++) buttons[i].disabled = true;
      showFeedback(result.correct, false);
    }

    var selected = {};
    if (kind === 'single') {
      for (var i = 0; i < buttons.length; i++) {
        (function (btn) {
          var idx = parseInt(btn.getAttribute('data-index') || '0', 10);
          btn.addEventListener('click', function () { chooseSingle(idx, btn); });
        })(buttons[i]);
      }
      return;
    }
    if (kind === 'multi') {
      for (var j = 0; j < buttons.length; j++) {
        (function (btn) {
          var idx = parseInt(btn.getAttribute('data-index') || '0', 10);
          btn.addEventListener('click', function () {
            if (selected[idx]) delete selected[idx]; else selected[idx] = true;
            btn.classList.toggle('is-selected', !!selected[idx]);
            btn.setAttribute('aria-pressed', selected[idx] ? 'true' : 'false');
          });
        })(buttons[j]);
      }
      function checkMulti() {
        var chosen = Object.keys(selected).map(function (k) { return parseInt(k, 10); }).sort(function (a, b) { return a - b; });
        if (!chosen.length) {
          if (feedback) {
            feedback.textContent = 'Select at least one option first.';
            feedback.hidden = false;
            feedback.classList.remove('is-correct');
            feedback.classList.add('is-wrong');
          }
          return;
        }
        for (var k = 0; k < buttons.length; k++) buttons[k].disabled = true;
        var result = markAnswer(chosen);
        showFeedback(result.correct, result.partial);
        if (checkBtn) checkBtn.hidden = true;
      }
      if (checkBtn) checkBtn.addEventListener('click', checkMulti);
      return;
    }
    if (kind === 'numeric') {
      function checkNumeric() {
        if (!numericInput) return;
        var raw = String(numericInput.value || '').trim();
        var value = raw === '' ? NaN : Number(raw);
        if (!isFinite(value)) {
          if (feedback) {
            feedback.textContent = 'Type a numeric answer first.';
            feedback.hidden = false;
            feedback.classList.remove('is-correct');
            feedback.classList.add('is-wrong');
          }
          return;
        }
        if (isNaN(correctValue)) return;
        var eps = 1e-9 * Math.max(1, Math.abs(correctValue));
        var isRight = Math.abs(value - correctValue) <= tolerance + eps;
        numericInput.disabled = true;
        showFeedback(isRight, false);
        if (checkBtn) checkBtn.hidden = true;
      }
      if (checkBtn) checkBtn.addEventListener('click', checkNumeric);
      if (numericInput) {
        numericInput.addEventListener('keydown', function (ev) {
          if (ev.key === 'Enter') { ev.preventDefault(); checkNumeric(); }
        });
      }
    }
  }

  function init() {
    var cards = document.querySelectorAll('.mcq-quiz-card');
    for (var i = 0; i < cards.length; i++) initCard(cards[i]);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
