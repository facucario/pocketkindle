/*
 * PocketKindle library paging.
 *
 * The server sends a batch of articles. This shows only as many as fit on
 * the screen, so the Newer / Older buttons are always visible without
 * scrolling, and those buttons move through the batch screen by screen.
 * Paging past either end of the batch loads the neighbouring batch from the
 * server.
 *
 * Plain ES5 for the Kindle's browser.
 */
(function () {
  var list = document.getElementById('lib-list');
  var pager = document.getElementById('lib-pager');
  if (!list || !pager) return;

  var prevBtn = document.getElementById('lib-prev');
  var nextBtn = document.getElementById('lib-next');
  var info = document.getElementById('lib-info');

  var folder = pager.getAttribute('data-folder');
  var batch = parseInt(pager.getAttribute('data-batch'), 10) || 1;
  var hasPrevBatch = pager.getAttribute('data-has-prev') === '1';
  var hasNextBatch = pager.getAttribute('data-has-next') === '1';
  // Articles in the batches after this one.
  var articlesAfter = parseInt(pager.getAttribute('data-after'), 10) || 0;
  var prevHref = prevBtn.getAttribute('href');
  var nextHref = nextBtn.getAttribute('href');

  var items = [];
  for (var i = 0; i < list.childNodes.length; i++) {
    var node = list.childNodes[i];
    if (node.tagName && node.tagName.toLowerCase() === 'li') items.push(node);
  }

  var screens = [[]];  // each screen is a list of item indexes
  var screen = 0;

  // ---------- helpers ----------

  function hasClass(el, name) {
    return (' ' + el.className + ' ').indexOf(' ' + name + ' ') !== -1;
  }

  function setClass(el, name, on) {
    var has = hasClass(el, name);
    if (on && !has) el.className += ' ' + name;
    if (!on && has) {
      el.className = (' ' + el.className + ' ').replace(' ' + name + ' ', ' ')
        .replace(/^\s+|\s+$/g, '');
    }
  }

  function sget(key) {
    try { return window.sessionStorage.getItem(key); } catch (e) { return null; }
  }

  function sset(key, value) {
    try { window.sessionStorage.setItem(key, value); } catch (e) {}
  }

  // Screens in earlier batches, so page numbers carry on across batches.
  // Only known when you paged here from the previous batch.
  var offsetKey = 'pk_lib_off_' + folder + '_' + batch;
  var offset = batch === 1 ? 0 : parseInt(sget(offsetKey), 10);
  if (isNaN(offset)) offset = null;

  // ---------- layout ----------

  function paginate() {
    for (var n = 0; n < items.length; n++) items[n].style.display = '';
    setClass(pager, 'pager-idle', false);

    var listRect = list.getBoundingClientRect();
    var top = listRect.top + (window.pageYOffset || 0);
    // Room the pager needs below the list, including its margin.
    var pagerBottom = pager.getBoundingClientRect().bottom;
    var pagerRoom = pagerBottom - listRect.bottom;
    // Space under the pager (page padding), measured rather than guessed.
    var body = document.body;
    var below = body.getBoundingClientRect().bottom - pagerBottom +
      (parseFloat(window.getComputedStyle(body).marginBottom) || 0);
    if (below < 0 || below > 200) below = 24;
    var available = window.innerHeight - top - pagerRoom - below - 2;
    if (available < 100) available = 100;

    screens = [];
    var current = [];
    var used = 0;
    for (var m = 0; m < items.length; m++) {
      var h = items[m].offsetHeight;
      if (current.length && used + h > available) {
        screens.push(current);
        current = [];
        used = 0;
      }
      current.push(m);
      used += h;
    }
    if (current.length) screens.push(current);
    if (!screens.length) screens = [[]];
  }

  function render() {
    var visible = {};
    var shown = screens[screen];
    for (var n = 0; n < shown.length; n++) visible[shown[n]] = true;
    for (var m = 0; m < items.length; m++) {
      items[m].style.display = visible[m] ? '' : 'none';
    }

    var canPrev = screen > 0 || hasPrevBatch;
    var canNext = screen < screens.length - 1 || hasNextBatch;
    setClass(prevBtn, 'btn-disabled', !canPrev);
    setClass(nextBtn, 'btn-disabled', !canNext);
    setClass(pager, 'pager-idle', !canPrev && !canNext);

    if (offset !== null) {
      // Later batches aren't laid out yet, so estimate their screens from
      // how many articles fit on a screen in this one.
      var later = Math.ceil(articlesAfter * screens.length / items.length);
      info.innerHTML = 'Page ' + (offset + screen + 1) + ' of ' +
        (later ? 'about ' : '') + (offset + screens.length + later);
    } else {
      info.innerHTML = 'Page ' + (screen + 1);
    }

    sset('pk_lib_' + folder + '_' + batch, String(screen));
    // Keep the screen in the address (without a new history entry), so
    // reloading or coming back lands on the same screen.
    try { window.location.replace('#p=' + (screen + 1)); } catch (e) {}
  }

  // ---------- buttons ----------

  prevBtn.onclick = function () {
    if (screen > 0) {
      screen--;
      render();
    } else if (hasPrevBatch && prevHref) {
      window.location.href = prevHref + '#last';
    }
    return false;
  };

  nextBtn.onclick = function () {
    if (screen < screens.length - 1) {
      screen++;
      render();
    } else if (hasNextBatch && nextHref) {
      if (offset !== null) {
        sset('pk_lib_off_' + folder + '_' + (batch + 1), String(offset + screens.length));
      }
      window.location.href = nextHref + '#p=1';
    }
    return false;
  };

  // Archive / Move to Unread reload the page: come back to this screen.
  var forms = list.getElementsByTagName('form');
  for (var f = 0; f < forms.length; f++) {
    forms[f].onsubmit = function () {
      var action = this.getAttribute('action').split('#')[0];
      this.setAttribute('action', action + '#p=' + (screen + 1));
      return true;
    };
  }

  // Re-split after the space changes, keeping the first article shown.
  function repaginate() {
    var first = screens[screen][0] || 0;
    paginate();
    screen = 0;
    for (var s = 0; s < screens.length; s++) {
      for (var t = 0; t < screens[s].length; t++) {
        if (screens[s][t] === first) screen = s;
      }
    }
    render();
  }

  var resizeTimer = null;
  window.onresize = function () {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(repaginate, 150);
  };

  // The base page's timer calls this when the Undo banner times out: hide
  // it and fill the freed space with more articles.
  window.pkHideBanner = function () {
    var banner = document.getElementById('pk-undo');
    if (!banner || banner.style.display === 'none') return;
    banner.style.display = 'none';
    repaginate();
  };

  // ---------- start ----------

  paginate();

  var hash = window.location.hash || '';
  var match = hash.match(/^#p=(\d+)$/);
  if (hash === '#last') {
    screen = screens.length - 1;
  } else if (match) {
    screen = parseInt(match[1], 10) - 1;
  } else if (/\/(read\/|articles\/\d+\/move)/.test(document.referrer || '')) {
    // Back from an article via "Library", or from the Move page: return to the screen you were on.
    screen = parseInt(sget('pk_lib_' + folder + '_' + batch), 10) || 0;
  }
  screen = Math.max(0, Math.min(screens.length - 1, screen || 0));
  render();

  // Follow #p=N changes made outside the buttons (e.g. a typed address).
  window.onhashchange = function () {
    var m = (window.location.hash || '').match(/^#p=(\d+)$/);
    if (!m) return;
    var wanted = Math.max(0, Math.min(screens.length - 1, parseInt(m[1], 10) - 1));
    if (wanted !== screen) { screen = wanted; render(); }
  };
})();
