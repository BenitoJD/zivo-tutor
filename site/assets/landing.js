(function () {
  "use strict";

  // Nav gets a slightly deeper surface once the page scrolls.
  var navWrap = document.getElementById("zvNavWrap");
  if (navWrap) {
    var onScroll = function () {
      navWrap.classList.toggle("is-scrolled", window.scrollY > 12);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  var reduceMotion = function () {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  };
  var spotlightTimers = new WeakMap();
  function spotlight(el) {
    if (!el) return;
    el.classList.remove("is-spotlight");
    void el.offsetWidth;
    el.classList.add("is-spotlight");
    var prev = spotlightTimers.get(el);
    if (prev) window.clearTimeout(prev);
    spotlightTimers.set(el, window.setTimeout(function () {
      el.classList.remove("is-spotlight");
    }, 1800));
  }

  // Sample lesson: quick check with friendly feedback.
  var feedback = document.getElementById("zvQuizFeedback");
  var options = Array.prototype.slice.call(document.querySelectorAll(".zv-opt"));
  var messages = {
    yes: "That's it. Ice is less dense than water, so it floats.",
    no: "Not quite. Think about how tightly the water is packed. Try again."
  };
  options.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var correct = btn.getAttribute("data-correct") === "yes";
      options.forEach(function (other) {
        other.classList.remove("is-correct", "is-wrong");
      });
      btn.classList.add(correct ? "is-correct" : "is-wrong");
      if (feedback) {
        feedback.hidden = false;
        feedback.textContent = messages[correct ? "yes" : "no"];
        feedback.classList.toggle("is-wrong", !correct);
      }
    });
  });

  // Sample lesson: flip the flashcard.
  var flip = document.getElementById("zvFlip");
  var flipText = document.getElementById("zvFlipText");
  var flipHint = document.getElementById("zvFlipHint");
  var card = { front: "What happens to water when it freezes?", back: "Its tiny parts line up with extra space between them, so ice takes up more room.", flipped: false };
  if (flip && flipText && flipHint) {
    flip.addEventListener("click", function () {
      card.flipped = !card.flipped;
      flip.setAttribute("aria-expanded", card.flipped ? "true" : "false");
      flipText.textContent = card.flipped ? card.back : card.front;
      flipText.classList.toggle("is-answer", card.flipped);
      flipHint.textContent = card.flipped ? "Tap to flip back" : "Tap to flip";
    });
  }

  // Sample lesson: follow-up chips update the answer or point at its practice card.
  var answerCard = document.getElementById("zvSampleAnswer");
  var badge = document.getElementById("zvAnswerBadge");
  var answerCopy = document.getElementById("zvAnswerCopy");
  var chips = Array.prototype.slice.call(document.querySelectorAll(".zv-chip"));
  var quizCard = document.querySelector(".zv-quiz");
  var firstOption = options[0] || null;
  var views = {
    idea: {
      label: "The big idea",
      html: 'Ice is <strong>less dense than water</strong>. When water freezes, its tiny parts line up with extra space between them. The same amount of water takes up more room, so ice floats.'
    },
    simple: {
      label: "In plain words",
      html: 'Ice <strong>spreads out</strong> when it freezes. The same water takes up more space, so it is less dense than the water around it and floats.'
    },
    example: {
      label: "Everyday example",
      html: 'Think of a <strong>crowded room</strong>. When the same people spread out, they need much more space. Water does the same when it freezes into ice.'
    }
  };
  function setView(key) {
    var view = views[key] || views.idea;
    if (!answerCard || !badge || !answerCopy) return;
    answerCard.setAttribute("data-view", key);
    badge.textContent = view.label;
    answerCopy.innerHTML = view.html;
    chips.forEach(function (chip) {
      var name = chip.getAttribute("data-zv-chip");
      if (name === "simple" || name === "example") {
        var on = key !== "idea" && name === key;
        chip.classList.toggle("is-active", on);
        chip.setAttribute("aria-pressed", on ? "true" : "false");
      }
    });
    answerCopy.classList.remove("is-swapping");
    void answerCopy.offsetWidth;
    answerCopy.classList.add("is-swapping");
  }
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      var key = chip.getAttribute("data-zv-chip");
      if (key === "simple" || key === "example") {
        var current = answerCard ? answerCard.getAttribute("data-view") : "idea";
        setView(current === key ? "idea" : key);
        return;
      }
      if (key === "quiz" && quizCard) {
        quizCard.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "nearest" });
        spotlight(quizCard);
        if (firstOption) firstOption.focus({ preventScroll: true });
        return;
      }
      if (key === "cards" && flip) {
        if (!card.flipped) flip.click();
        flip.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "nearest" });
        spotlight(flip);
        flip.focus({ preventScroll: true });
      }
    });
  });

  // FAQs: keep the list tidy by closing other open answers.
  var faqs = Array.prototype.slice.call(document.querySelectorAll(".zv-faq-list details"));
  faqs.forEach(function (item) {
    item.addEventListener("toggle", function () {
      if (!item.open) return;
      faqs.forEach(function (other) {
        if (other !== item) other.open = false;
      });
    });
  });
})();
