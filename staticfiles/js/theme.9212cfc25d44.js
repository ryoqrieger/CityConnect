/*
 * theme.js - light / dark theme.
 * Loaded in <head> WITHOUT defer, so data-theme is on <html> before anything is painted (no white flash).
 * The choice lives in this browser only: "light", "dark" or nothing ("Auto" = follow the device).
 * The button is <button data-theme-toggle> and steps Auto -> Light -> Dark -> Auto.
 */
(function () {
  'use strict';

  var KEY = 'cc-theme';
  var LABELS = { auto: 'Theme: Auto', light: 'Theme: Light', dark: 'Theme: Dark' };
  var NEXT = { auto: 'light', light: 'dark', dark: 'auto' };
  var device = window.matchMedia('(prefers-color-scheme: dark)');
  var choice = read();

  function read() {
    try {
      var saved = window.localStorage.getItem(KEY);
      return saved === 'light' || saved === 'dark' ? saved : 'auto';
    } catch (e) {
      return 'auto';   // storage can be blocked: the theme then follows the device
    }
  }

  function save(value) {
    try {
      if (value === 'auto') { window.localStorage.removeItem(KEY); }
      else { window.localStorage.setItem(KEY, value); }
    } catch (e) { /* the choice just lasts for this page */ }
  }

  function apply() {
    var theme = choice === 'auto' ? (device.matches ? 'dark' : 'light') : choice;
    document.documentElement.setAttribute('data-theme', theme);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute('content', theme === 'dark' ? '#17161A' : '#FFB800'); }
    document.querySelectorAll('[data-theme-toggle]').forEach(function (button) {
      button.textContent = LABELS[choice];
      button.hidden = false;
    });
  }

  apply();
  document.addEventListener('DOMContentLoaded', apply);   // the button exists only now
  if (device.addEventListener) { device.addEventListener('change', apply); }
  window.addEventListener('storage', function (e) {       // changed in another tab
    if (e.key === KEY || e.key === null) { choice = read(); apply(); }
  });
  window.addEventListener('pageshow', function () { choice = read(); apply(); });  // Back button

  document.addEventListener('click', function (e) {
    if (!e.target.closest('[data-theme-toggle]')) { return; }
    choice = NEXT[choice];
    save(choice);
    apply();
  });
})();