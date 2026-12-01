/* Chat page: sends messages without reloading and checks for new ones every few seconds.
   Message text is always inserted with textContent, never as HTML. */
(function () {
  var root = document.getElementById('chat');
  if (!root) { return; }

  var log = document.getElementById('chat-log');
  var form = document.getElementById('chat-form');
  var input = document.getElementById('chat-input');
  var errorBox = document.getElementById('chat-error');
  var olderButton = document.getElementById('chat-older');
  var seen = {};
  var lastId = parseInt(root.dataset.lastId, 10) || 0;
  var firstId = parseInt(root.dataset.firstId, 10) || 0;
  var pollMs = (parseInt(root.dataset.pollSeconds, 10) || 4) * 1000;
  var failures = 0;
  var timer = null;

  Array.prototype.forEach.call(log.querySelectorAll('[data-id]'), function (el) { seen[el.dataset.id] = true; });
  log.scrollTop = log.scrollHeight;

  function showError(text) {
    errorBox.textContent = text || '';
    errorBox.hidden = !text;
  }

  function bubble(m) {
    var wrap = document.createElement('div');
    wrap.className = 'chat-bubble ' + (m.mine ? 'sent' : 'received');
    wrap.dataset.id = String(m.id);
    var text = document.createElement('div');
    text.textContent = m.content;
    var meta = document.createElement('div');
    meta.className = 'chat-meta';
    meta.textContent = m.time;
    wrap.appendChild(text);
    wrap.appendChild(meta);
    return wrap;
  }

  function appendMessages(list) {
    var empty = document.getElementById('chat-empty');
    var stick = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    list.forEach(function (m) {
      if (seen[m.id]) { return; }
      seen[m.id] = true;
      if (empty) { empty.remove(); empty = null; }
      log.appendChild(bubble(m));
      if (m.id > lastId) { lastId = m.id; }
    });
    if (stick || list.some(function (m) { return m.mine; })) { log.scrollTop = log.scrollHeight; }
  }

  function updateBadge(total) {
    var link = document.querySelector('.nav-item[href="' + root.dataset.inboxUrl + '"]');
    if (!link) { return; }
    var badge = link.querySelector('.nav-badge');
    if (total > 0) {
      if (!badge) {
        badge = document.createElement('span');
        badge.className = 'nav-badge';
        link.insertBefore(badge, link.querySelector('.nav-arrow'));
      }
      badge.textContent = String(total);
    } else if (badge) {
      badge.remove();
    }
  }

  function schedule(delay) {
    window.clearTimeout(timer);
    timer = window.setTimeout(poll, delay);
  }

  function poll() {
    if (document.hidden) { schedule(pollMs); return; }  // no checking while the tab is hidden
    fetch(root.dataset.pollUrl + '?after=' + lastId, { headers: { 'Accept': 'application/json' }, credentials: 'same-origin' })
      .then(function (r) {
        if (!r.ok) { throw new Error(String(r.status)); }
        return r.json();
      })
      .then(function (data) {
        failures = 0;
        appendMessages(data.messages);
        updateBadge(data.unread_total);
        schedule(pollMs);
      })
      .catch(function () {
        failures += 1;  // back off while the server is unhappy, up to one minute
        schedule(Math.min(pollMs * Math.pow(2, failures), 60000));
      });
  }

  document.addEventListener('visibilitychange', function () { if (!document.hidden) { schedule(0); } });

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    var content = input.value.trim();
    if (!content) { return; }
    showError('');
    var button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    fetch(root.dataset.sendUrl, {
      method: 'POST', body: new FormData(form), credentials: 'same-origin',
      headers: { 'Accept': 'application/json' }
    })
      .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
      .then(function (result) {
        if (!result.ok) { showError(result.body.error || 'Could not send your message.'); return; }
        input.value = '';
        appendMessages([result.body.message]);
      })
      .catch(function () { showError('Could not send your message. Check your connection.'); })
      .then(function () { button.disabled = false; input.focus(); });
  });

  input.addEventListener('keydown', function (event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  if (olderButton) {
    olderButton.addEventListener('click', function () {
      olderButton.disabled = true;
      fetch(root.dataset.olderUrl + '?before=' + firstId, { headers: { 'Accept': 'application/json' }, credentials: 'same-origin' })
        .then(function (r) {
          if (!r.ok) { throw new Error(String(r.status)); }
          return r.json();
        })
        .then(function (data) {
          var oldHeight = log.scrollHeight;
          var anchor = olderButton.nextSibling;
          data.messages.forEach(function (m) {
            if (seen[m.id]) { return; }
            seen[m.id] = true;
            log.insertBefore(bubble(m), anchor);
          });
          if (data.messages.length) { firstId = data.messages[0].id; }
          log.scrollTop = log.scrollHeight - oldHeight;
          if (data.has_older) { olderButton.disabled = false; } else { olderButton.remove(); }
        })
        .catch(function () { olderButton.disabled = false; showError('Could not load older messages.'); });
    });
  }

  schedule(pollMs);
})();