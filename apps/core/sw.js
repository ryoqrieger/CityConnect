/*
 * The service worker. apps/core/pwa.py serves it at /sw.js with a CONFIG line on top.
 *
 *   - Pages always come from the internet. If that fails, the offline page is shown.
 *   - Design files (under CONFIG.staticUrl) are kept on the device.
 *   - Nothing else is touched or saved: no mails, profiles, form posts or JSON.
 */
'use strict';

var CACHE = 'cityconnect-' + CONFIG.version;
// collectstatic puts a fingerprint in the name (site.1a2b3c4d5e6f.css): such a file never changes
var FINGERPRINT = /\.[0-9a-f]{12}\.[a-z0-9]+$/;

self.addEventListener('install', function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) {
    // no cookies for the offline page, so it is fetched as a signed-out visitor sees it
    var page = new Request(CONFIG.offlineUrl, { credentials: 'omit', cache: 'reload' });
    return cache.addAll([page].concat(CONFIG.assets));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (event) {
  event.waitUntil(caches.keys().then(function (names) {
    return Promise.all(names.filter(function (name) {
      return name.indexOf('cityconnect-') === 0 && name !== CACHE;
    }).map(function (name) { return caches.delete(name); }));
  }).then(function () { return self.clients.claim(); }));
});

function keep(request, response) {
  if (!response.ok) { return Promise.resolve(response); }
  var copy = response.clone();
  return caches.open(CACHE)
    .then(function (cache) { return cache.put(request, copy); })
    .catch(function () { /* a full disk must not break the page */ })
    .then(function () { return response; });
}

function fromStatic(request, url) {
  var download = function () {
    return fetch(request).then(function (response) { return keep(request, response); });
  };
  var saved = function () { return caches.match(request, { cacheName: CACHE }); };
  if (FINGERPRINT.test(url.pathname)) {
    return saved().then(function (hit) { return hit || download(); });
  }
  // no fingerprint (local development): ask the server first, use the saved copy only when offline
  return download().catch(function () {
    return saved().then(function (hit) { return hit || Response.error(); });
  });
}

self.addEventListener('fetch', function (event) {
  var request = event.request;
  var url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) { return; }

  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(function () {
      return caches.match(CONFIG.offlineUrl, { cacheName: CACHE }).then(function (page) {
        return page || Response.error();
      });
    }));
  } else if (url.pathname.indexOf(CONFIG.staticUrl) === 0) {
    event.respondWith(fromStatic(request, url));
  }
});