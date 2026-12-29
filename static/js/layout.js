/*
 * layout.js - tiny site-wide behaviour (no framework, no inline handlers).
 *   1. Mobile sidebar open/close
 *   2. Password show/hide buttons   (.password-toggle[data-target="input-id"])
 *   3. Dismissible flash messages    (.alert-close) + auto-hide for success
 *   4. Confirm before submitting     (<form data-confirm="Are you sure?">)
 */
(function () {
  'use strict';

  /* ---------- 1. Mobile sidebar ---------- */
  var sidebar = document.getElementById('sidebar');
  var burger = document.getElementById('hamburger-btn');
  var backdrop = document.getElementById('sidebar-backdrop');

  function setSidebar(open) {
    if (!sidebar || !burger) { return; }
    sidebar.classList.toggle('open', open);
    if (backdrop) { backdrop.classList.toggle('is-visible', open); }
    document.body.classList.toggle('no-scroll', open);
    burger.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  if (burger) {
    burger.addEventListener('click', function () {
      setSidebar(!sidebar.classList.contains('open'));
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', function () { setSidebar(false); });
  }
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { setSidebar(false); }
  });

  /* ---------- 2. Password toggle, 3. Alert close ---------- */
  document.addEventListener('click', function (e) {
    var toggle = e.target.closest('.password-toggle');
    if (toggle) {
      var input = document.getElementById(toggle.getAttribute('data-target'));
      if (!input) { return; }
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      toggle.textContent = show ? '●—●' : '◡—◡';
      toggle.setAttribute('aria-pressed', show ? 'true' : 'false');
      return;
    }

    var close = e.target.closest('.alert-close');
    if (close) {
      var alertBox = close.closest('.alert');
      if (alertBox) { alertBox.remove(); }
    }
  });

  var SUCCESS_HIDE_MS = 6000;
  document.querySelectorAll('.alert-success').forEach(function (el) {
    window.setTimeout(function () { el.remove(); }, SUCCESS_HIDE_MS);
  });

  /* ---------- 4. Confirm before submit ---------- */
  document.addEventListener('submit', function (e) {
    // a button may carry its own question (one form, several actions)
    var message = (e.submitter && e.submitter.getAttribute('data-confirm')) || e.target.getAttribute('data-confirm');
    if (message && !window.confirm(message)) {
      e.preventDefault();
    }
  });

  /* ---------- 5. Tick all (<input type="checkbox" data-check-all="name">) ---------- */
  document.addEventListener('change', function (e) {
    var name = e.target.getAttribute('data-check-all');
    if (!name) { return; }
    document.querySelectorAll('input[type="checkbox"][name="' + name + '"]').forEach(function (box) {
      box.checked = e.target.checked;
    });
  });
})();