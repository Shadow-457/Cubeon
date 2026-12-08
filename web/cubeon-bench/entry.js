(function () {
  'use strict';
  var surface = document.currentScript.dataset.benchSurface;
  var fileMode = location.protocol === 'file:';
  if (fileMode) {
    document.addEventListener('DOMContentLoaded', function () {
      document.querySelectorAll('a[href="landing"], a[href="workspace"]').forEach(function (link) {
        link.setAttribute('href', link.getAttribute('href') + '.html');
      });
    }, {once: true});
  }
  try {
    if (surface === 'workspace') {
      localStorage.setItem('cb-bench-entered', '1');
      return;
    }
    if (/\/landing(?:\.html)?\/?$/.test(location.pathname) || location.hash) return;
    var previous = null;
    try { previous = JSON.parse(localStorage.getItem('cb-data') || 'null'); } catch (_) {}
    if (localStorage.getItem('cb-bench-entered') === '1' ||
        previous && (Array.isArray(previous.projects) || previous.onboarded)) {
      var target = fileMode ? 'workspace.html' : 'workspace';
      location.replace(new URL(target, document.baseURI).href);
    }
  } catch (_) {}
})();
