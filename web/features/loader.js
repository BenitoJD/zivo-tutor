/* Zivo feature modules loader. Downloads modules in parallel and executes them
   in deterministic order via external <script> tags so HTTP caching and ETag/304
   work cleanly without inline script injection. */
(function () {
  var files = [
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
    "personalization.js"
  ];
  var target = document.head || document.body || document.documentElement;
  for (var i = 0; i < files.length; i++) {
    var s = document.createElement('script');
    s.src = '/features/' + files[i];
    s.async = false;
    s.defer = true;
    target.appendChild(s);
  }
})();
