/*
 * Marks the user's Instapaper highlights in the article, with their notes.
 *
 * Instapaper gives each highlight as its text plus which occurrence of that
 * text it is. A passage can run across links, bold text and paragraphs, so
 * this matches against the article's text as one string and then marks the
 * pieces of it in each text node.
 *
 * Runs before reader.js lays out the pages. Plain ES5 for the Kindle's
 * browser.
 */
(function () {
  var reader = document.getElementById('reader');
  var data = document.getElementById('pk-highlights');
  if (!reader || !data) return;
  var highlights = JSON.parse(data.textContent);

  // Parts of the page inside #reader that aren't the article itself.
  var NOT_ARTICLE = { 'pk-heading': 1, 'pk-meta': 1, 'pk-finish': 1, 'pk-end': 1 };
  // Tags that don't separate words; anything else counts as a space.
  var INLINE = /^(a|abbr|b|bdi|bdo|cite|code|del|dfn|em|font|i|ins|kbd|mark|q|s|samp|small|span|strike|strong|sub|sup|time|tt|u|var|wbr)$/;
  var SPACE = /[\s\u00a0\u200b\ufeff]/;

  // ---------- the article as one string ----------

  var text = '';     // whitespace runs collapsed to one space
  var nodes = [];    // the text nodes
  var nodeAt = [];   // for each character of text: index into nodes, or -1
  var offsetAt = []; // ...and its offset in that node

  function addSpace() {
    if (!text || text.charAt(text.length - 1) === ' ') return;
    text += ' ';
    nodeAt.push(-1);
    offsetAt.push(0);
  }

  function read(el) {
    for (var child = el.firstChild; child; child = child.nextSibling) {
      if (child.nodeType === 3) {
        var value = child.nodeValue;
        var index = nodes.push(child) - 1;
        for (var i = 0; i < value.length; i++) {
          var c = value.charAt(i);
          if (SPACE.test(c)) { addSpace(); continue; }
          text += c;
          nodeAt.push(index);
          offsetAt.push(i);
        }
      } else if (child.nodeType === 1 && !NOT_ARTICLE[child.id]) {
        var tag = child.tagName.toLowerCase();
        if (tag === 'script' || tag === 'style') continue;
        var inline = INLINE.test(tag);
        if (!inline) addSpace();
        read(child);
        if (!inline) addSpace();
      }
    }
  }

  // ---------- finding a passage ----------

  function tidy(s) {
    return s.replace(/[\s\u00a0\u200b\ufeff]+/g, ' ').replace(/^ | $/g, '');
  }

  // Highlight text can contain HTML. Parsed in a separate document, so
  // nothing in it loads or runs.
  function withoutTags(s) {
    var doc = document.implementation.createHTMLDocument('');
    doc.body.innerHTML = s;
    return doc.body.textContent || '';
  }

  // Start of the wanted occurrence, or of the last one if there are fewer.
  function findIn(haystack, passage, occurrence) {
    if (!passage) return -1;
    var found = -1;
    var at = haystack.indexOf(passage);
    for (var n = 0; at !== -1; n++) {
      found = at;
      if (n >= occurrence) break;
      at = haystack.indexOf(passage, at + passage.length);
    }
    return found;
  }

  // Where a passage is in the text, as [start, end], or null.
  function find(passage, occurrence) {
    var start = findIn(text, passage, occurrence);
    if (start !== -1) return [start, start + passage.length];

    // Passages across paragraphs can come without a space between them, so
    // try again ignoring spaces. Only for long ones: short ones could match
    // the wrong words ("cat" in "magic at").
    var bare = passage.replace(/ /g, '');
    if (bare.length < 20) return null;
    var bareText = '', indexes = [];
    for (var i = 0; i < text.length; i++) {
      if (text.charAt(i) === ' ') continue;
      bareText += text.charAt(i);
      indexes.push(i);
    }
    start = findIn(bareText, bare, occurrence);
    if (start === -1) return null;
    return [indexes[start], indexes[start + bare.length - 1] + 1];
  }

  // ---------- marking ----------

  var ranges = {}; // node index -> [[start, end], ...]
  var notes = {};  // node index -> [{ at: offset, note: text }, ...]

  function mark(start, end, note) {
    var last = -1;
    for (var i = start; i < end; i++) {
      var n = nodeAt[i];
      if (n === -1) continue;
      if (!ranges[n]) ranges[n] = [];
      if (n !== last) ranges[n].push([offsetAt[i], offsetAt[i] + 1]);
      else ranges[n][ranges[n].length - 1][1] = offsetAt[i] + 1;
      last = n;
    }
    if (note && last !== -1) {
      if (!notes[last]) notes[last] = [];
      notes[last].push({ at: offsetAt[end - 1] + 1, note: note });
    }
  }

  function makeNote(note) {
    var el = document.createElement('span');
    el.className = 'pk-note';
    el.appendChild(document.createTextNode('Note: ' + note));
    return el;
  }

  // Replace a text node with plain and marked pieces, plus any notes.
  function rebuild(n) {
    var value = nodes[n].nodeValue;
    var spans = ranges[n];
    var nodeNotes = notes[n] || [];
    var cuts = [0, value.length];
    var i;
    for (i = 0; i < spans.length; i++) cuts.push(spans[i][0], spans[i][1]);
    cuts.sort(function (a, b) { return a - b; });

    var out = document.createDocumentFragment();
    for (var c = 1; c < cuts.length; c++) {
      var from = cuts[c - 1], to = cuts[c];
      if (from === to) continue;
      var piece = document.createTextNode(value.substring(from, to));
      var marked = false;
      for (i = 0; i < spans.length; i++) {
        if (spans[i][0] <= from && spans[i][1] >= to) marked = true;
      }
      if (marked) {
        var el = document.createElement('mark');
        el.className = 'pk-hl';
        el.appendChild(piece);
        piece = el;
      }
      out.appendChild(piece);
      for (i = 0; i < nodeNotes.length; i++) {
        if (nodeNotes[i].at === to) out.appendChild(makeNote(nodeNotes[i].note));
      }
    }
    nodes[n].parentNode.replaceChild(out, nodes[n]);
  }

  // Highlights whose text isn't in this version of the article are listed
  // after it instead of being dropped.
  function listMissing(missing) {
    var section = document.createElement('div');
    section.className = 'pk-missing';
    var heading = document.createElement('h3');
    heading.appendChild(document.createTextNode('Other highlights'));
    section.appendChild(heading);
    for (var i = 0; i < missing.length; i++) {
      var p = document.createElement('p');
      var el = document.createElement('mark');
      el.className = 'pk-hl';
      el.appendChild(document.createTextNode(missing[i].text));
      p.appendChild(el);
      if (missing[i].note) p.appendChild(makeNote(missing[i].note));
      section.appendChild(p);
    }
    reader.insertBefore(section, document.getElementById('pk-finish'));
  }

  // ---------- start ----------

  read(reader);
  var missing = [];
  for (var h = 0; h < highlights.length; h++) {
    var highlight = highlights[h];
    var passage = tidy(highlight.text);
    var place = find(passage, highlight.position);
    if (!place && /[<&]/.test(passage)) {
      passage = tidy(withoutTags(highlight.text));
      place = find(passage, highlight.position);
    }
    if (place) mark(place[0], place[1], highlight.note);
    else if (passage) missing.push({ text: passage, note: highlight.note });
  }
  for (var n in ranges) if (ranges.hasOwnProperty(n)) rebuild(n);
  if (missing.length) listMissing(missing);
})();
