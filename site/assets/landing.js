(function () {
  "use strict";

  // Nav gets a slightly deeper shadow once the page scrolls.
  var navWrap = document.getElementById("zvNavWrap");
  if (navWrap) {
    var onScroll = function () {
      navWrap.classList.toggle("is-scrolled", window.scrollY > 12);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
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
