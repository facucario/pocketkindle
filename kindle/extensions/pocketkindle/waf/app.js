/*
 * PocketKindle app shell (Mesquite web app on a jailbroken Kindle).
 *
 * Shows the PocketKindle website full-screen in an iframe named "pk-app".
 * Every page of the site, seeing that name, posts {"pk":"hello"} here when it
 * loads and {"pk":"exit"} when its Exit button is tapped. If a page loads without a
 * hello (server down, wrong address, no Wi-Fi), this shows a screen with
 * "Try again" and "Exit", so you're never stuck in a full-screen app.
 *
 * Plain ES5: Mesquite is an old WebKit.
 */
(function () {
  var FIRST_WAIT_MS = 15000;  // how long the first page may take to load

  var server = (window.PK_SERVER || '').replace(/\/+$/, '');
  var startUrl = server + '/';

  var frame = null;
  var started = false;
  var lastHello = 0;
  var checkTimer = null;

  var statusBox = document.getElementById('pk-status');
  var statusText = document.getElementById('pk-status-text');
  var statusUrl = document.getElementById('pk-status-url');

  function log(msg) {
    try { kindle.device.log('PocketKindle', msg, 'info'); } catch (e) {}
  }

  function exitApp() {
    log('exit');
    try {
      kindle.appmgr.start('com.lab126.booklet.home');
      return;
    } catch (e) {
      log('exit failed: ' + e);
    }
    // Not on a Kindle (e.g. testing in a desktop browser).
    statusText.innerHTML = 'Closed.';
  }

  function showStatus(text) {
    statusText.innerHTML = text;
    statusUrl.innerHTML = server || '(no server set)';
    statusBox.style.display = 'block';
  }

  function hideStatus() {
    statusBox.style.display = 'none';
  }

  function cantReach() {
    showStatus('Can\u2019t reach your PocketKindle server. Check that Wi-Fi is on ' +
      'and the server is running at:');
  }

  // Each time the frame finishes loading a page, expect a hello from it.
  // The first page is covered by the timer in load() instead, since the
  // frame also fires load for its initial blank page.
  function onFrameLoad() {
    if (!lastHello) return;
    var loadedAt = new Date().getTime();
    if (checkTimer) clearTimeout(checkTimer);
    checkTimer = setTimeout(function () {
      // The hello is sent while the page loads, just before this event.
      if (loadedAt - lastHello > 3000) cantReach();
    }, 2500);
  }

  function onMessage(e) {
    if (!frame || e.source !== frame.contentWindow) return;
    var data = e.data;
    if (typeof data === 'string') {
      try { data = JSON.parse(data); } catch (x) { return; }
    }
    if (!data || !data.pk) return;
    if (data.pk === 'hello') {
      lastHello = new Date().getTime();
      if (checkTimer) { clearTimeout(checkTimer); checkTimer = null; }
      hideStatus();
    } else if (data.pk === 'exit') {
      exitApp();
    }
  }

  // A fresh frame for every attempt: setting the same address again doesn't
  // reliably reload a frame that shows an error page.
  function load() {
    lastHello = 0;
    showStatus('Opening\u2026');
    if (frame && frame.parentNode) frame.parentNode.removeChild(frame);
    frame = document.createElement('iframe');
    frame.id = 'pk-frame';
    // The site recognises the app by this name (see templates/base.html).
    frame.name = 'pk-app';
    frame.onload = onFrameLoad;
    document.body.appendChild(frame);
    frame.src = startUrl;
    // Also covers a page that never finishes loading at all.
    if (checkTimer) clearTimeout(checkTimer);
    checkTimer = setTimeout(function () {
      if (!lastHello) cantReach();
    }, FIRST_WAIT_MS);
  }

  function start() {
    if (started) return;
    started = true;
    log('start ' + startUrl);

    if (!server) {
      showStatus('No server address is set. Edit SERVER_URL in ' +
        'extensions/pocketkindle/pocketkindle.conf, then open PocketKindle ' +
        'from KUAL again.');
      return;
    }

    window.addEventListener('message', onMessage, false);
    load();
  }

  document.getElementById('pk-retry').onclick = function () {
    if (started && server) load(); else start();
    return false;
  };
  document.getElementById('pk-exit').onclick = function () {
    exitApp();
    return false;
  };

  // Start when the Kindle's app manager says go; fall back to a timer in
  // case that event never arrives (or we're not on a Kindle).
  try {
    if (window.Kindle && Kindle.use) {
      Kindle.use(function (b) {
        b.applicationManager.addEventListener('go', start);
      });
    }
  } catch (e) {
    log('no app manager: ' + e);
  }
  setTimeout(start, 2000);
})();
