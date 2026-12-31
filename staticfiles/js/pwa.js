/*
 * pwa.js - installable app.
 *   1. Registers the service worker (/sw.js), which provides the offline page.
 *   2. Shows the "Install app" button (<button data-install-app>) when the browser offers installing.
 *      iPhones never offer it: there the way is Share -> Add to Home Screen.
 */
(function () {
  'use strict';

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js').catch(function () { /* the site works without it */ });
    });
  }

  var offer = null;

  function buttons(visible) {
    document.querySelectorAll('[data-install-app]').forEach(function (button) { button.hidden = !visible; });
  }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    offer = e;
    buttons(true);
  });
  window.addEventListener('appinstalled', function () { offer = null; buttons(false); });

  document.addEventListener('click', function (e) {
    if (!offer || !e.target.closest('[data-install-app]')) { return; }
    offer.prompt();
    offer = null;      // a browser offer can be used only once
    buttons(false);
  });
})();