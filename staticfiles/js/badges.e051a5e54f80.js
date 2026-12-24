/*
 * badges.js - keeps the sidebar counts (Notifications, Mail, Requests) fresh without a page reload.
 *
 * It asks /badges/ now and then, only while this tab is visible, and updates the pills that carry
 * data-badge="mail|notifications|requests". The address and the pause come from data attributes on
 * the script tag (no inline script). It stops for good if the visitor is no longer signed in.
 */
(function () {
  'use strict';

  var tag = document.currentScript;
  var url = tag && tag.getAttribute('data-url');
  var seconds = parseInt(tag && tag.getAttribute('data-seconds'), 10) || 60;
  var pills = document.querySelectorAll('[data-badge]');
  if (!url || !pills.length || !window.fetch) { return; }

  var timer = null;
  var busy = false;
  var stopped = false;

  function show(counts) {
    Array.prototype.forEach.call(pills, function (pill) {
      var n = parseInt(counts[pill.getAttribute('data-badge')], 10) || 0;
      pill.textContent = n > 0 ? String(n) : '';
      pill.hidden = n <= 0;
    });
  }

  function refresh() {
    if (busy || stopped || document.hidden) { return; }
    busy = true;
    fetch(url, { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'application/json' } })
      .then(function (response) {
        if (response.status === 401 || response.status === 403) { stopped = true; return null; }
        return response.ok ? response.json() : null;
      })
      .then(function (counts) { if (counts) { show(counts); } })
      .catch(function () { /* offline or a hiccup: try again next time */ })
      .then(function () { busy = false; });
  }

  function schedule() {
    window.clearInterval(timer);
    if (!stopped && !document.hidden) { timer = window.setInterval(refresh, seconds * 1000); }
  }

  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) { refresh(); }
    schedule();
  });
  schedule();
})();