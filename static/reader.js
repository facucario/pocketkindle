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

  // classList isn't available on older Kindle browsers.
  function hasClass(el, name) {
    return (' ' + el.className + ' ').indexOf(' ' + name + ' ') !== -1;
  }

  function addClass(el, name) {
    if (!hasClass(el, name)) el.className += ' ' + name;
  }

  function removeClass(el, name) {
    el.className = (' ' + el.className + ' ').replace(' ' + name + ' ', ' ')
      .replace(/^\s+|\s+$/g, '');
  }

  function setCookie(name, value) {
    document.cookie = name + '=' + value + '; path=/; max-age=31536000; samesite=lax';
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
    if (page < pages - 1) { page++; keptAnchor = null; show(); }
  }

  function prev() {
    if (hideBanners()) return;
    if (page > 0) { page--; keptAnchor = null; show(); }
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

  // The base page's timer calls this when the Undo banner times out, so the
  // page re-flows into the freed space without losing your place.
  window.pkHideBanner = function () { hideBanners(); };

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

  function pageOfRect(rect) {
    return Math.floor((rect.left - reader.getBoundingClientRect().left + 1) / stride);
  }

  function pageOf(el) {
    var rects = el.getClientRects();
    if (!rects.length) return -1;
    return pageOfRect(rects[0]);
  }

  // The exact spot in the text at the top-left of the page (a text node and
  // an offset into it), so after re-flowing we can go to the page that has
  // that same word. Needs caretRangeFromPoint / caretPositionFromPoint.
  function findTextAnchor() {
    if (!document.caretRangeFromPoint && !document.caretPositionFromPoint) return null;
    var chrome = document.getElementById('pk-chrome');
    var oldVisibility = chrome ? chrome.style.visibility : '';
    if (chrome) chrome.style.visibility = 'hidden'; // don't hit the toolbar
    var rect = viewport.getBoundingClientRect();
    var found = null;
    // Walk down the left edge until we land on text (skipping gaps
    // between paragraphs, images, etc.).
    for (var y = rect.top + 3; y < rect.top + rect.height * 0.5 && !found; y += 8) {
      for (var x = rect.left + 2; x < rect.left + 60 && !found; x += 12) {
        var node = null, offset = 0;
        if (document.caretRangeFromPoint) {
          var r = document.caretRangeFromPoint(x, y);
          if (r) { node = r.startContainer; offset = r.startOffset; }
        } else {
          var pos = document.caretPositionFromPoint(x, y);
          if (pos) { node = pos.offsetNode; offset = pos.offset; }
        }
        if (node && node.nodeType === 3 && reader.contains(node)) found = { node: node, offset: offset };
      }
    }
    if (chrome) chrome.style.visibility = oldVisibility;
    return found;
  }

  function pageOfTextAnchor(a) {
    try {
      var range = document.createRange();
      var len = a.node.nodeValue.length;
      var start = Math.min(a.offset, Math.max(0, len - 1));
      range.setStart(a.node, start);
      range.setEnd(a.node, Math.min(len, start + 1));
      var rects = range.getClientRects();
      if (!rects.length) return -1;
      return pageOfRect(rects[0]);
    } catch (e) {
      return -1;
    }
  }

  // Fallback: the block at the top of the current page — the last one that
  // starts before this page, or right at its top edge.
  function findBlockAnchor() {
    if (!reader.querySelectorAll) return null;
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

  // Apply a change that re-flows the text, then go to the page that has the
  // words that were at the top of the screen.
  //
  // The spot is remembered until the next page turn: after a re-flow those
  // words can sit lower on the page, and anchoring the next change to the
  // new top would creep backwards with every tweak.
  var keptAnchor = null;

  function relayoutKeepingPlace(change) {
    if (!paged) { change(); return; }
    var fraction = currentFraction();
    var textAnchor = keptAnchor || findTextAnchor();
    keptAnchor = textAnchor;
    var blockAnchor = textAnchor ? null : findBlockAnchor();
    change();
    layout(fraction);
    var p = -1;
    if (textAnchor) p = pageOfTextAnchor(textAnchor);
    else if (blockAnchor) p = pageOf(blockAnchor);
    if (p >= 0 && p < pages) { page = p; show(); }
  }

  function setFont(level) {
    level = Math.max(0, Math.min(sizes.length - 1, level));
    if (level === fontLevel) return;
    relayoutKeepingPlace(function () {
      fontLevel = level;
      reader.style.fontSize = sizes[level] + 'em';
      setCookie('pk_font', level);
      updateFontButtons();
    });
  }

  function updateFontButtons() {
    var dec = document.getElementById('pk-font-dec');
    var inc = document.getElementById('pk-font-inc');
    if (dec) dec.disabled = fontLevel <= 0;
    if (inc) inc.disabled = fontLevel >= sizes.length - 1;
    var label = document.getElementById('pk-size');
    if (label) label.innerHTML = (fontLevel + 1) + ' of ' + sizes.length;
  }

  var decBtn = document.getElementById('pk-font-dec');
  var incBtn = document.getElementById('pk-font-inc');
  if (decBtn) decBtn.onclick = function () { setFont(fontLevel - 1); };
  if (incBtn) incBtn.onclick = function () { setFont(fontLevel + 1); };
  updateFontButtons();

  // ---------- toolbar and Aa panel ----------

  var aaBtn = document.getElementById('pk-aa');
  // "Always shown" in Settings: the bar never hides, so only the Aa panel
  // opens and closes.
  var barFixed = hasClass(body, 'rs-bar-fixed');

  function chromeVisible() {
    return hasClass(body, barFixed ? 'pk-panel-open' : 'pk-chrome-on');
  }

  function showChrome() {
    addClass(body, 'pk-chrome-on');
  }

  function hideChrome() {
    removeClass(body, 'pk-chrome-on');
    closePanel();
  }

  function openPanel() {
    addClass(body, 'pk-panel-open');
    if (aaBtn) aaBtn.setAttribute('aria-expanded', 'true');
  }

  function closePanel() {
    removeClass(body, 'pk-panel-open');
    if (aaBtn) aaBtn.setAttribute('aria-expanded', 'false');
  }

  if (aaBtn) {
    aaBtn.onclick = function () {
      if (hasClass(body, 'pk-panel-open')) closePanel(); else openPanel();
    };
  }

  // Theme, typeface, spacing and margins: same cookies as the Settings page,
  // applied straight away as classes on <body>.
  function setOption(name, value, button) {
    var prefix = 'rs-' + name + '-';
    if (hasClass(body, prefix + value)) return;
    var apply = function () {
      var parts = body.className.split(/\s+/);
      var kept = [];
      for (var n = 0; n < parts.length; n++) {
        if (parts[n] && parts[n].indexOf(prefix) !== 0) kept.push(parts[n]);
      }
      kept.push(prefix + value);
      body.className = kept.join(' ');
    };
    setCookie('pk_' + name, value);
    // The theme only changes colours; everything else re-flows the text.
    if (name === 'theme') apply(); else relayoutKeepingPlace(apply);

    var siblings = button.parentNode.getElementsByTagName('button');
    for (var n = 0; n < siblings.length; n++) removeClass(siblings[n], 'is-on');
    addClass(button, 'is-on');
  }

  var panel = document.getElementById('pk-panel');
  if (panel) {
    var optionBtns = panel.getElementsByTagName('button');
    for (var b = 0; b < optionBtns.length; b++) {
      if (optionBtns[b].getAttribute('data-setting')) {
        optionBtns[b].onclick = function () {
          setOption(this.getAttribute('data-setting'), this.getAttribute('data-value'), this);
        };
      }
    }
  }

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

  // ---------- like button ----------

  // Sends the Like form in the background, so you keep your place. Without
  // JavaScript the form still works, but returns to the library.
  var likeForm = document.getElementById('pk-like-form');
  if (likeForm) {
    likeForm.onsubmit = function () {
      var button = document.getElementById('pk-like');
      var field = likeForm.elements.liked;
      var liked = field.value === '1'; // the state being asked for
      var xhr = new XMLHttpRequest();
      xhr.open('POST', likeForm.getAttribute('action'), true);
      xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
      xhr.onreadystatechange = function () {
        if (xhr.readyState !== 4) return;
        button.disabled = false;
        if (xhr.status !== 204) {
          button.innerHTML = 'Try again';
          return;
        }
        button.innerHTML = liked ? 'Liked' : 'Like';
        removeClass(button, 'btn-primary');
        if (liked) addClass(button, 'btn-primary');
        field.value = liked ? '0' : '1';
        // The address says whether it's liked; keep it right for reloads.
        try {
          var url = window.location.href.replace(/([?&])l=1(&|$)/, '$1').replace(/[?&]$/, '');
          if (liked) url += (url.indexOf('?') === -1 ? '?' : '&') + 'l=1';
          window.history.replaceState(null, '', url);
        } catch (e) {}
      };
      button.disabled = true;
      xhr.send('ajax=1&liked=' + field.value);
      return false;
    };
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

  // Tap zones, like a Kindle:
  //   top strip or centre  -> show the toolbar
  //   left third           -> previous page
  //   anywhere else        -> next page
  // While the toolbar is showing, any tap on the page just hides it. If it's
  // set to always show, the first zone isn't needed and turns pages too.
  viewport.onclick = function (e) {
    e = e || window.event;
    var target = e.target || e.srcElement;
    if (isControl(target)) return; // let links and buttons work
    if (chromeVisible()) { hideChrome(); return; }
    var rect = viewport.getBoundingClientRect();
    var x = (e.clientX - rect.left) / rect.width;
    var y = (e.clientY - rect.top) / rect.height;
    var inTop = y < 0.15;
    var inCentre = x > 1 / 3 && x < 2 / 3 && y > 0.3 && y < 0.7;
    if (!barFixed && (inTop || inCentre)) {
      hideBanners();
      showChrome();
      return;
    }
    if (x < 1 / 3) prev(); else next();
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
      hideChrome();
      if (dx < 0) next(); else prev();
    }
  }, false);

  document.onkeydown = function (e) {
    e = e || window.event;
    var k = e.keyCode;
    if (k === 27) { hideChrome(); return false; }   // Esc
    if (k === 77) {                                 // M toggles the toolbar
      if (chromeVisible()) hideChrome(); else showChrome();
      return false;
    }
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
