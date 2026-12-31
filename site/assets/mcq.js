/* Zivo public MCQ explainer self-check: progressive enhancement only.
   The answer and full explanation are always present in the static HTML. */
(function () {
  'use strict';

  function initCard(card) {
    if (!card || card.getAttribute('data-mcq-ready') === '1') return;
    card.setAttribute('data-mcq-ready', '1');
    var answer = parseInt(card.getAttribute('data-answer') || '0', 10);
    if (isNaN(answer) || answer < 0 || answer > 4) answer = 0;
    var correctLetter = card.getAttribute('data-correct-letter') || '';
    var correctText = card.getAttribute('data-correct-text') || '';
    var core = card.getAttribute('data-core') || '';
    var buttons = card.querySelectorAll('.mcq-option');
    var feedback = card.querySelector('.mcq-quiz-feedback');
    var hint = card.querySelector('.mcq-quiz-hint');

    function clearMarks() {
      for (var i = 0; i < buttons.length; i++) {
        buttons[i].classList.remove('is-correct', 'is-wrong');
        buttons[i].setAttribute('aria-pressed', 'false');
      }
    }

    function choose(index, button) {
      clearMarks();
      var correctBtn = null;
      for (var i = 0; i < buttons.length; i++) {
        if (parseInt(buttons[i].getAttribute('data-index') || '-1', 10) === answer) correctBtn = buttons[i];
      }
      if (correctBtn) {
        correctBtn.classList.add('is-correct');
        correctBtn.setAttribute('aria-pressed', 'true');
      }
      var isRight = index === answer;
      if (!isRight && button) {
        button.classList.add('is-wrong');
        button.setAttribute('aria-pressed', 'true');
      }
      if (feedback) {
        var text = isRight
          ? 'Correct. ' + core
          : 'Not quite. The correct answer is ' + correctLetter + ' - ' + correctText + '. ' + core;
        feedback.textContent = text;
        feedback.hidden = false;
        feedback.classList.toggle('is-correct', isRight);
        feedback.classList.toggle('is-wrong', !isRight);
      }
      if (hint) hint.hidden = true;
    }

    for (var i = 0; i < buttons.length; i++) {
      (function (btn) {
        var idx = parseInt(btn.getAttribute('data-index') || '0', 10);
        btn.addEventListener('click', function () { choose(idx, btn); });
      })(buttons[i]);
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
