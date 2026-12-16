/*
 * prefetch.js - starts loading a sidebar page while the pointer is still on its link,
 * so the click feels instant. No framework, no inline handlers.
 *
 * Only links marked data-prefetch are touched. The sidebar marks its menu links and nothing
 * else, because every one of those pages only READS data. A page that changes anything when it
 * opens (or a logout) must never get this attribute.
 *
 * It stays quiet on "Data Saver" and on slow (2G) connections, and loads each page at most once.
 */
(function () {
  'use strict';

  var connection = navigator.connection || {};
  if (connection.saveData || /(^|-)2g$/.test(connection.effectiveType || '')) { return; }

  var HOVER_DELAY_MS = 65;   // ignore a pointer that is only passing over the link
  var requested = {};
  var timer = null;

  function menuLink(target) {
    return target && target.closest ? target.closest('a[data-prefetch]') : null;
  }

  function prefetch(anchor) {
    var url;
    try { url = new URL(anchor.href, window.location.href); } catch (e) { return; }
    if (url.origin !== window.location.origin) { return; }
    if (url.pathname === window.location.pathname && url.search === window.location.search) { return; }
    if (requested[url.href]) { return; }
    requested[url.href] = true;

    var hint = document.createElement('link');
    hint.rel = 'prefetch';
    hint.as = 'document';
    hint.href = url.href;
    document.head.appendChild(hint);
  }

  document.addEventListener('mouseover', function (event) {
    var anchor = menuLink(event.target);
    if (!anchor) { return; }
    window.clearTimeout(timer);
    timer = window.setTimeout(function () { prefetch(anchor); }, HOVER_DELAY_MS);
  });

  document.addEventListener('mouseout', function (event) {
    if (menuLink(event.target)) { window.clearTimeout(timer); }
  });

  document.addEventListener('focusin', function (event) {
    var anchor = menuLink(event.target);
    if (anchor) { prefetch(anchor); }
  });

  document.addEventListener('touchstart', function (event) {
    var anchor = menuLink(event.target);
    if (anchor) { prefetch(anchor); }
  }, { passive: true });
})();