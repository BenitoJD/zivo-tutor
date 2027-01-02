(function () {
  "use strict";

  // Header gets a stronger hairline border once scrolled.
  var navWrap = document.getElementById("zvNavWrap");
  if (navWrap) {
    var onScroll = function () {
      navWrap.classList.toggle("is-scrolled", window.scrollY > 12);
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  // Dual-theme toggle (Light white default + Dark obsidian), synced with /login and the app.
  var themeBtn = document.getElementById("zvThemeToggle");
  var themeLabel = themeBtn ? themeBtn.querySelector("[data-zv-theme-label]") : null;
  function syncThemeBtn(theme) {
    if (!themeBtn) return;
    var isDark = theme === "dark";
    themeBtn.setAttribute("aria-pressed", isDark ? "true" : "false");
    themeBtn.setAttribute("aria-label", isDark ? "Switch to white light theme" : "Switch to dark theme");
    if (themeLabel) themeLabel.textContent = isDark ? "Light" : "Dark";
  }
  var curTheme = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  syncThemeBtn(curTheme);
  if (typeof MutationObserver === "function") {
    new MutationObserver(function () {
      syncThemeBtn(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      syncThemeBtn(next);
      try { localStorage.setItem("zivo-theme", next); } catch (e) {}
    });
  }
  window.addEventListener("storage", function (e) {
    if (e.key === "zivo-theme" && (e.newValue === "light" || e.newValue === "dark")) {
      document.documentElement.dataset.theme = e.newValue;
      syncThemeBtn(e.newValue);
    }
  });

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

  // Hero console tabs: Ask / Voice / Upload.
  var consoleTabs = Array.prototype.slice.call(document.querySelectorAll("[data-zv-tab]"));
  var consolePanels = Array.prototype.slice.call(document.querySelectorAll(".zv-console-panel"));
  function activateConsoleTab(tab) {
    var targetId = tab.getAttribute("aria-controls");
    consoleTabs.forEach(function (btn) {
      var selected = btn === tab;
      btn.setAttribute("aria-selected", selected ? "true" : "false");
      btn.tabIndex = selected ? 0 : -1;
    });
    consolePanels.forEach(function (panel) {
      panel.hidden = panel.id !== targetId;
    });
  }
  consoleTabs.forEach(function (tab, idx) {
    tab.tabIndex = idx === 0 ? 0 : -1;
    tab.addEventListener("click", function () {
      activateConsoleTab(tab);
    });
    tab.addEventListener("keydown", function (e) {
      var nextIdx = -1;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % consoleTabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + consoleTabs.length) % consoleTabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = consoleTabs.length - 1;
      else return;
      e.preventDefault();
      activateConsoleTab(consoleTabs[nextIdx]);
      consoleTabs[nextIdx].focus();
    });
  });

  // Hero console copy buttons.
  function legacyCopy(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return !!ok;
    } catch (e) {
      return false;
    }
  }
  var copyButtons = Array.prototype.slice.call(document.querySelectorAll("[data-zv-copy]"));
  copyButtons.forEach(function (btn) {
    var timer = null;
    var origLabel = btn.textContent || "Copy";
    btn.addEventListener("click", function () {
      var text = btn.getAttribute("data-zv-copy") || "";
      if (!text) return;
      var setLabel = function (ok) {
        btn.classList.toggle("is-done", !!ok);
        btn.textContent = ok ? "Copied" : "Copy failed";
        if (timer) window.clearTimeout(timer);
        timer = window.setTimeout(function () {
          btn.classList.remove("is-done");
          btn.textContent = origLabel;
        }, 1600);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { setLabel(true); }).catch(function () { setLabel(legacyCopy(text)); });
      } else {
        setLabel(legacyCopy(text));
      }
    });
  });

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

  // Mobile menu: close on link tap, outside click, or Escape.
  var mobMenu = document.querySelector(".zv-mob-menu");
  if (mobMenu) {
    Array.prototype.slice.call(mobMenu.querySelectorAll("a")).forEach(function (a) {
      a.addEventListener("click", function () { mobMenu.open = false; });
    });
    document.addEventListener("click", function (e) {
      if (mobMenu.open && !mobMenu.contains(e.target)) mobMenu.open = false;
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && mobMenu.open) mobMenu.open = false;
    });
  }

  // Interactive Study Modes Slider (terracotta clay showcase card).
  var modeCard = document.querySelector("[data-zv-modes]");
  if (modeCard) {
    var modeSlides = [
      { tag: "Voice tutoring", title: "Talk through tough ideas like a real study session", text: "Tap the orb, speak freely with on-device transcription, and hear calm spoken replies while you follow the transcript.", href: "#sample", cta: "See sample lesson" },
      { tag: "Documents first", title: "Bring your own PDFs, slides, and handwritten notes", text: "Ground every explanation in your actual syllabus. Upload files up to 1 GB and turn dense pages into calm notes.", href: "./how-it-works/", cta: "See how it works" },
      { tag: "Active recall", title: "Turn every answer into quizzes and flashcards", text: "Check what stuck right inside the lesson. One tap saves flashcards and practice questions straight to your shelf.", href: "./mcq/", cta: "Browse MCQ library" },
      { tag: "Visual thinking", title: "See the structure with clean inline diagrams", text: "Flowcharts, timelines, mind maps, and redrawn diagrams appear right beside the explanation when words are not enough.", href: "#sample", cta: "View sample" },
      { tag: "Spaced review", title: "Remember next month without late-night cramming", text: "Your Learning Ledger surfaces every concept right before it fades, tracking steady mastery across weeks.", href: "./compare/", cta: "Compare tools" }
    ];
    var modeImgs = Array.prototype.slice.call(modeCard.querySelectorAll("[data-mode-img]"));
    var modeTag = modeCard.querySelector("[data-mode-tag]");
    var modeTitle = modeCard.querySelector("[data-mode-title]");
    var modeText = modeCard.querySelector("[data-mode-text]");
    var modeCount = modeCard.querySelector("[data-mode-count]");
    var modeCta = modeCard.querySelector("[data-mode-cta]");
    var modePrev = modeCard.querySelector("[data-mode-prev]");
    var modeNext = modeCard.querySelector("[data-mode-next]");
    var modeAppBase = modeCard.getAttribute("data-app-base") || "";
    var modeIdx = 0;
    function renderMode(nextIdx) {
      modeIdx = ((nextIdx % modeSlides.length) + modeSlides.length) % modeSlides.length;
      var s = modeSlides[modeIdx];
      modeImgs.forEach(function (img, i) {
        var on = i === modeIdx;
        img.classList.toggle("is-on", on);
        img.setAttribute("aria-hidden", on ? "false" : "true");
      });
      if (modeTag) modeTag.textContent = s.tag;
      if (modeTitle) modeTitle.textContent = s.title;
      if (modeText) modeText.textContent = s.text;
      if (modeCount) modeCount.innerHTML = (modeIdx + 1) + " <span>/ " + modeSlides.length + "</span>";
      if (modeCta) {
        var href = s.href;
        if (href.indexOf("{{APP_BASE}}") === 0) href = modeAppBase + href.slice("{{APP_BASE}}".length);
        modeCta.setAttribute("href", href);
        var lbl = modeCta.querySelector("[data-mode-cta-label]");
        if (lbl) lbl.textContent = s.cta;
      }
    }
    if (modePrev) modePrev.addEventListener("click", function () { renderMode(modeIdx - 1); });
    if (modeNext) modeNext.addEventListener("click", function () { renderMode(modeIdx + 1); });
  }

  // 5-second interactive Hero Mini-Check (zero sign-in proof).
  var hqBtn = document.getElementById("zvHeroCheckBtn");
  var hqPanel = document.getElementById("zvHeroQuiz");
  var hqFb = document.getElementById("zvHeroQuizFb");
  if (hqBtn && hqPanel) {
    hqBtn.addEventListener("click", function () {
      var open = !hqPanel.hidden;
      hqPanel.hidden = open;
      hqBtn.setAttribute("aria-expanded", open ? "false" : "true");
    });
    hqPanel.querySelectorAll("[data-zv-hq]").forEach(function (opt) {
      opt.addEventListener("click", function () {
        var right = opt.getAttribute("data-zv-hq") === "1";
        hqPanel.querySelectorAll("[data-zv-hq]").forEach(function (b) {
          b.classList.remove("is-ok", "is-bad");
          if (b.getAttribute("data-zv-hq") === "1") b.classList.add("is-ok");
        });
        if (!right) opt.classList.add("is-bad");
        if (hqFb) {
          hqFb.hidden = false;
          hqFb.textContent = right
            ? "Spot on. Hydrogen bonds expand water into an open lattice (~9% larger volume)."
            : "Close - mass stays the same. Hydrogen bonds lock ice into a roomier lattice.";
        }
      });
    });
  }

  // Gentle scroll reveal for below-the-fold sections (graceful fallback if unsupported).
  if (!reduceMotion() && "IntersectionObserver" in window) {
    var revealTargets = Array.prototype.slice.call(document.querySelectorAll(".zv-reveal"));
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.remove("is-waiting");
          io.unobserve(entry.target);
        }
      });
    }, { rootMargin: "0px 0px -40px 0px", threshold: 0.01 });
    revealTargets.forEach(function (el) {
      var rect = el.getBoundingClientRect();
      if (rect.top > window.innerHeight * 0.95) {
        el.classList.add("is-waiting");
        io.observe(el);
      }
    });
  }
})();
