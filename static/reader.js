/*
 * PocketKindle reader.
 *
 * Paged mode lays the whole article out in CSS columns exactly as wide and
 * tall as the screen, so each column is one page filled with as much text as
 * fits. Turning a page just shifts the columns sideways.
 *
 * Written in plain ES5 (no arrow functions, let/const, classList, etc.) so it
 * runs on the Kindle's experimental browser.
 */
(function () {
  var reader = document.getElementById('reader');
  if (!reader) return;

  var body = document.body;
  var paged = (' ' + body.className + ' ').indexOf(' reader-paged ') !== -1;
  var viewport = document.getElementById('pk-viewport');
  var foot = document.getElementById('pk-foot');
  var pageLabel = document.getElementById('pk-page');
  var endMarker = document.getElementById('pk-end');
  var bookmarkId = reader.getAttribute('data-bookmark-id');
  var progressUrl = reader.getAttribute('data-progress-url');

  var sizes = reader.getAttribute('data-font-sizes').split(',');
  for (var i = 0; i < sizes.length; i++) sizes[i] = parseFloat(sizes[i]);
  var fontLevel = parseInt(reader.getAttribute('data-font-level'), 10) || 0;

  var GAP = 40;        // px between columns; hidden off-screen
  var pageWidth = 0;
  var stride = 0;      // pageWidth + GAP
  var pages = 1;
  var page = 0;

  // ---------- storage helpers ----------

  function store(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) {}
  }

  function load(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }

  function setStyle(el, prop, value) {
    // Set both prefixed and unprefixed versions.
    el.style[prop] = value;
    el.style['webkit' + prop.charAt(0).toUpperCase() + prop.slice(1)] = value;
  }

  // ---------- pagination ----------

  function currentFraction() {
    return pages > 1 ? page / pages : 0;
  }

  function layout(fraction) {
    if (!paged) return;

    // Size the viewport to whatever is left of the screen below the toolbar.
    viewport.style.height = 'auto';
    reader.style.height = 'auto';
    var top = viewport.getBoundingClientRect().top + (window.pageYOffset || 0);
    var footH = foot ? foot.offsetHeight : 0;
    var height = window.innerHeight - top - footH - 8;
    if (height < 120) height = 120;

    pageWidth = viewport.clientWidth;
    stride = pageWidth + GAP;

    viewport.style.height = height + 'px';
    reader.style.height = height + 'px';
    reader.style.width = pageWidth + 'px';
    setStyle(reader, 'columnWidth', pageWidth + 'px');
    setStyle(reader, 'columnGap', GAP + 'px');
    setStyle(reader, 'columnFill', 'auto');

    // Keep images and wide blocks inside one page.
    var imgs = reader.getElementsByTagName('img');
    for (var j = 0; j < imgs.length; j++) {
      imgs[j].style.maxHeight = Math.floor(height * 0.9) + 'px';
    }

    // Count pages from the column the end marker landed in.
    reader.style.left = '0px';
    var endLeft = endMarker.getBoundingClientRect().left - reader.getBoundingClientRect().left;
    pages = Math.max(1, Math.floor((endLeft + 1) / stride) + 1);

    page = Math.min(pages - 1, Math.max(0, Math.floor(fraction * pages + 0.0001)));
    show(false);
  }

  // save: false when only re-drawing (first load, rotation), so opening an
  // article doesn't overwrite the saved position before you've read anything.
  function show(save) {
    reader.style.left = (-page * stride) + 'px';
    if (pageLabel) {
      var left = pages - page - 1;
      pageLabel.innerHTML = (page + 1) + ' of ' + pages +
        (left > 0 ? ' · ' + left + (left === 1 ? ' page left' : ' pages left') : ' · end');
    }
    if (save === false) return;
    // Reaching the last page counts as finished.
    savePosition(page >= pages - 1 && pages > 1 ? 1 : currentFraction());
  }

  function next() {
    if (hideBanners()) return;
    if (page < pages - 1) { page++; show(); }
  }

  function prev() {
    if (hideBanners()) return;
    if (page > 0) { page--; show(); }
  }

  // Messages above the article (like "Archived … Undo") take reading space,
  // so they go away on the first page turn. Returns true if it hid any; the
  // page is re-laid out in place and that tap doesn't also turn the page.
  var bannersHidden = false;
  function hideBanners() {
    if (bannersHidden) return false;
    bannersHidden = true;
    var all = document.getElementsByTagName('div');
    var found = [];
    for (var n = 0; n < all.length; n++) {
      if ((' ' + all[n].className + ' ').indexOf(' flash ') !== -1) found.push(all[n]);
    }
    if (!found.length) return false;
    relayoutKeepingPlace(function () {
      for (var m = 0; m < found.length; m++) found[m].style.display = 'none';
    });
    return true;
  }

  // Taps on links and the end-of-article buttons shouldn't turn the page.
  function isControl(el) {
    while (el && el !== viewport) {
      var tag = el.tagName ? el.tagName.toLowerCase() : '';
      if (tag === 'a' && el.getAttribute('href')) return true;
      if (tag === 'button' || tag === 'input' || tag === 'select' || tag === 'label') return true;
      el = el.parentNode;
    }
    return false;
  }

  // ---------- font size ----------

  var BLOCKS = 'p,h1,h2,h3,h4,h5,h6,li,blockquote,pre,figure,img,table';

  function pageOf(el) {
    var rects = el.getClientRects();
    if (!rects.length) return -1;
    return Math.floor((rects[0].left - reader.getBoundingClientRect().left + 1) / stride);
  }

  // The block at the top of the current page: the last one that starts
  // before this page, or right at its top edge.
  function findAnchor() {
    if (!paged || !reader.querySelectorAll) return null;
    var els = reader.querySelectorAll(BLOCKS);
    var topEdge = viewport.getBoundingClientRect().top + 2;
    var anchor = null;
    for (var n = 0; n < els.length; n++) {
      var p = pageOf(els[n]);
      if (p < 0) continue;
      if (p > page) break;
      if (p === page && els[n].getClientRects()[0].top > topEdge) break;
      anchor = els[n];
    }
    return anchor;
  }

  // Apply a change that re-flows the text, then return to the paragraph
  // that was at the top of the page.
  function relayoutKeepingPlace(change) {
    if (!paged) { change(); return; }
    var fraction = currentFraction();
    var anchor = findAnchor();
    change();
    layout(fraction);
    if (anchor) {
      var p = pageOf(anchor);
      if (p >= 0 && p < pages) { page = p; show(); }
    }
  }

  function setFont(level) {
    level = Math.max(0, Math.min(sizes.length - 1, level));
    if (level === fontLevel) return;
    relayoutKeepingPlace(function () {
      fontLevel = level;
      reader.style.fontSize = sizes[level] + 'em';
      document.cookie = 'pk_font=' + level + '; path=/; max-age=31536000; samesite=lax';
      updateFontButtons();
    });
  }

  function updateFontButtons() {
    var dec = document.getElementById('pk-font-dec');
    var inc = document.getElementById('pk-font-inc');
    if (dec) dec.disabled = fontLevel <= 0;
    if (inc) inc.disabled = fontLevel >= sizes.length - 1;
  }

  var decBtn = document.getElementById('pk-font-dec');
  var incBtn = document.getElementById('pk-font-inc');
  if (decBtn) decBtn.onclick = function () { setFont(fontLevel - 1); };
  if (incBtn) incBtn.onclick = function () { setFont(fontLevel + 1); };
  updateFontButtons();

  // ---------- reading position (this device + Instapaper) ----------

  function now() {
    return Math.floor(new Date().getTime() / 1000);
  }

  var lastSent = null;
  var syncTimer = null;
  var pending = null;

  function savePosition(fraction) {
    fraction = Math.round(fraction * 10000) / 10000;
    var ts = now();
    store('pk_pos_' + bookmarkId, fraction + '|' + ts);
    if (fraction === lastSent) return;
    pending = { f: fraction, t: ts };
    // Wait for a pause in page turning so we don't call Instapaper on
    // every tap.
    if (syncTimer) clearTimeout(syncTimer);
    syncTimer = setTimeout(sendPosition, 2500);
  }

  function sendPosition(onUnload) {
    if (syncTimer) { clearTimeout(syncTimer); syncTimer = null; }
    if (!pending || !progressUrl) return;
    var body = 'progress=' + pending.f + '&ts=' + pending.t;
    lastSent = pending.f;
    pending = null;
    if (onUnload === true && navigator.sendBeacon && window.Blob) {
      navigator.sendBeacon(progressUrl, new Blob([body], { type: 'application/x-www-form-urlencoded' }));
      return;
    }
    try {
      var xhr = new XMLHttpRequest();
      xhr.open('POST', progressUrl, true);
      xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
      xhr.send(body);
    } catch (e) {}
  }

  function flushOnLeave() { sendPosition(true); }
  if (window.addEventListener) {
    window.addEventListener('pagehide', flushOnLeave, false);
    window.addEventListener('beforeunload', flushOnLeave, false);
  }

  // Where to start: this device's saved place or Instapaper's, whichever was
  // saved more recently. Instapaper's comes from other devices and apps.
  function startPosition() {
    var local = { f: 0, t: 0 };
    var raw = load('pk_pos_' + bookmarkId);
    if (raw) {
      var bits = String(raw).split('|');
      local.f = parseFloat(bits[0]) || 0;
      local.t = parseInt(bits[1], 10) || 0;
    }
    var remote = {
      f: parseFloat(reader.getAttribute('data-progress')) || 0,
      t: parseInt(reader.getAttribute('data-progress-ts'), 10) || 0
    };
    var best = remote.f > 0 && remote.t > local.t ? remote : local;
    lastSent = remote.f;
    // A finished article opens at the start again rather than on its last page.
    if (best.f >= 0.98) return 0;
    return Math.max(0, Math.min(1, best.f));
  }

  if (!paged) {
    // Scroll mode: same idea, using how far down the page you are.
    var scrollable = function () {
      return Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    };
    var startAt = startPosition();
    if (startAt > 0) window.scrollTo(0, Math.round(startAt * scrollable()));
    var scrollTimer = null;
    // Attach after the jump above, so it isn't counted as reading.
    setTimeout(function () { window.onscroll = onScroll; }, 500);
    var onScroll = function () {
      if (scrollTimer) clearTimeout(scrollTimer);
      scrollTimer = setTimeout(function () {
        var y = window.pageYOffset || document.documentElement.scrollTop || 0;
        savePosition(Math.min(1, y / scrollable()));
      }, 300);
    };
    return;
  }

  // ---------- paged mode setup ----------

  document.documentElement.className += ' pk-js';

  // Tap zones: left third goes back, the rest goes forward (like a Kindle).
  viewport.onclick = function (e) {
    e = e || window.event;
    var target = e.target || e.srcElement;
    if (isControl(target)) return; // let links and buttons work
    var rect = viewport.getBoundingClientRect();
    var x = e.clientX - rect.left;
    if (x < rect.width / 3) prev(); else next();
  };

  // Swipes, for touch screens that support them.
  var touchX = null, touchY = null;
  viewport.addEventListener('touchstart', function (e) {
    if (e.touches.length !== 1) { touchX = null; return; }
    touchX = e.touches[0].clientX;
    touchY = e.touches[0].clientY;
  }, false);
  viewport.addEventListener('touchmove', function (e) {
    if (touchX !== null) e.preventDefault(); // no scrolling/bouncing
  }, false);
  viewport.addEventListener('touchend', function (e) {
    if (touchX === null) return;
    var t = e.changedTouches[0];
    var dx = t.clientX - touchX, dy = t.clientY - touchY;
    touchX = null;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) {
      e.preventDefault(); // swallow the click that would follow
      if (dx < 0) next(); else prev();
    }
  }, false);

  document.onkeydown = function (e) {
    e = e || window.event;
    var k = e.keyCode;
    if (k === 39 || k === 34 || k === 32 || k === 40) { next(); return false; }
    if (k === 37 || k === 33 || k === 38) { prev(); return false; }
  };

  // Re-flow when the screen rotates or images finish loading.
  var resizeTimer = null;
  function relayoutSoon() {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { layout(currentFraction()); }, 150);
  }
  window.onresize = relayoutSoon;
  var images = reader.getElementsByTagName('img');
  for (var k = 0; k < images.length; k++) {
    if (!images[k].complete) {
      images[k].onload = relayoutSoon;
      images[k].onerror = relayoutSoon;
    }
  }

  layout(startPosition());
})();
