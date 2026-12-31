/* Zivo feature modules loader. Downloads modules in parallel and executes them
   in deterministic order via external <script> tags so HTTP caching and ETag/304
   work cleanly without inline script injection. */
(function () {
  var files = [
    "client_tts.js",
    "eta_client.js",
    "learning_chat.js",
    "whiteboard.js",
    "learning_verify.js",
    "learning_visuals.js",
    "learning_voice.js",
    "learning_access.js",
    "learning_practice.js",
    "reading_comfort.js",
    "growth.js",
    "ledger.js",
    "listen_pipeline.js",
    "sources.js",
    "practice_tools.js",
    "mcq_studio.js",
    "sharing.js",
    "tokens.js",
    "safety_ui.js",
    "retry.js",
    "personalization.js",
    "agi_verify.js",
    "companion.js"
  ];
  var sheets = [
    "learning_chat.css",
    "whiteboard.css",
    "learning_verify.css",
    "learning_visuals.css",
    "learning_voice.css",
    "learning_access.css",
    "learning_practice.css",
    "responsive.css",
    "agi_verify.css",
    "companion.css"
  ];
  var target = document.head || document.body || document.documentElement;
  for (var j = 0; j < sheets.length; j++) {
    var l = document.createElement('link');
    l.rel = 'stylesheet';
    l.href = '/features/' + sheets[j];
    target.appendChild(l);
  }
  for (var i = 0; i < files.length; i++) {
    var s = document.createElement('script');
    s.src = '/features/' + files[i];
    s.async = false;
    s.defer = true;
    target.appendChild(s);
  }
  // The static simple_study.css in <head> paints the new shell on first paint.
  // Move it and studio_theme.css to the end of the cascade so the unified
  // warm studio theme wins over every feature stylesheet once loaded.
  var studyCss = document.querySelector('link[rel="stylesheet"][href="/features/simple_study.css"]');
  if (!studyCss) {
    studyCss = document.createElement('link');
    studyCss.rel = 'stylesheet';
    studyCss.href = '/features/simple_study.css';
  }
  target.appendChild(studyCss);
  var studioCss = document.querySelector('link[rel="stylesheet"][href="/features/studio_theme.css"]');
  if (!studioCss) {
    studioCss = document.createElement('link');
    studioCss.rel = 'stylesheet';
    studioCss.href = '/features/studio_theme.css';
  }
  target.appendChild(studioCss);
})();
