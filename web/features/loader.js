/* Zivo feature modules loader. Each file is self-contained and attaches to existing
   globals/DOM. Missing files are skipped silently so partial deployments stay clean. */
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
  function loadNext(i) {
    if (i >= files.length) return;
    var name = files[i];
    fetch('/features/' + name, { method: 'GET', credentials: 'same-origin', cache: 'no-store' })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (text) {
        if (text) {
          try {
            var s = document.createElement('script');
            s.textContent = text + '\n//# sourceURL=/features/' + name;
            document.body.appendChild(s);
          } catch (e) {
            console.warn('[features] failed to execute ' + name, e);
          }
        }
      })
      .catch(function () {})
      .then(function () { loadNext(i + 1); });
  }
  loadNext(0);
})();
