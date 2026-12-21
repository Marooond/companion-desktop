// Pure helpers for the card window (SPEC Part D, "The card"): the small markdown it draws, pictures it
// may show, updates arriving after the card (pictures, proofs), when it hides, and the research kind's
// confidence, source kinds and proof notes. No DOM, so it runs under `node --test` (card-model.test.js).
(function (root) {
  'use strict';

  var HIDE_MS = 20000;               // longer than the message box: a card is for reading
  var WIDTH = { info: 440, compare: 620, research: 560 };

  // ------------------------------------------------------------------ text
  /* The body's markdown subset as blocks of runs, drawn with textContent (never innerHTML):
   * paragraphs, "- " or "* " lists, **bold** and *italic*. Anything else is plain text. */
  function runs(line) {
    var out = [], re = /(\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*)/g, last = 0, m;
    while ((m = re.exec(line))) {
      if (m.index > last) out.push({ text: line.slice(last, m.index) });
      if (m[2] != null) out.push({ text: m[2], b: true });
      else out.push({ text: m[3], i: true });
      last = re.lastIndex;
    }
    if (last < line.length) out.push({ text: line.slice(last) });
    return out;
  }

  function blocks(body) {
    var out = [], para = [], list = null;
    function flush() {
      if (para.length) out.push({ type: 'p', runs: runs(para.join(' ')) });
      para = [];
    }
    String(body || '').split('\n').forEach(function (raw) {
      var line = raw.trim();
      var item = line.match(/^[-*•]\s+(.*)$/);
      if (item) {
        flush();
        if (!list) { list = { type: 'ul', items: [] }; out.push(list); }
        list.items.push(runs(item[1]));
        return;
      }
      list = null;
      if (!line) { flush(); return; }
      para.push(line);
    });
    flush();
    return out;
  }

  function factText(f) {
    return f && f.label ? f.label + ' ' + f.value : (f && f.value) || '';
  }

  // ------------------------------------------------------------------ pictures and updates
  /* Only pictures the core made: never a remote address. */
  function safeImage(src) {
    return typeof src === 'string' && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(src) ? src : '';
  }

  function domain(url) {
    var m = String(url || '').match(/^https?:\/\/(?:www\.)?([^/:?#]+)/i);
    return m ? m[1].toLowerCase() : '';
  }

  function copy(o) {
    var n = {};
    for (var k in o) n[k] = o[k];
    return n;
  }

  /* A picture arrived: the card with it in place (item -1 is the card's own picture). */
  function withImage(card, ev) {
    if (!card || !ev || ev.id !== card.id) return card;
    var next = copy(card);
    if (ev.item === -1 || ev.item == null) {
      next.image = ev.image || ''; next.image_state = ev.state;
      return next;
    }
    if (!card.items || !card.items[ev.item]) return card;
    next.items = card.items.slice();
    next.items[ev.item] = copy(card.items[ev.item]);
    next.items[ev.item].image = ev.image || '';
    next.items[ev.item].image_state = ev.state;
    return next;
  }

  /* A research proof arrived: the card with that source replaced. */
  function withProof(card, ev) {
    var r = card && card.research;
    if (!r || !ev || ev.id !== card.id || !r.sources || !r.sources[ev.index] || !ev.source) return card;
    var next = copy(card);
    next.research = copy(r);
    next.research.sources = r.sources.slice();
    next.research.sources[ev.index] = ev.source;
    return next;
  }

  // ------------------------------------------------------------------ staying and hiding
  /* Milliseconds until the card hides (0: now), or null while it should stay: pinned, hovered or
   * being used from the keyboard. */
  function hideIn(state, now) {
    if (state.pinned || state.hovered || state.focused) return null;
    var left = (state.shownAt || 0) + (state.hideMs || HIDE_MS) - now;
    return left > 0 ? left : 0;
  }

  /* Whether the pointer is really over the card: it has to move there. A card that opens under a
   * pointer resting where it appears isn't being read, so it still hides. `seen` is the first spot
   * the pointer was seen at since the card opened (null before), "x,y". */
  function hoverAt(seen, x, y) {
    var at = x + ',' + y;
    return { seen: seen === null ? at : seen, hovered: seen !== null && seen !== at };
  }

  function position(got) {
    return got && got.total > 1 ? got.pos + ' / ' + got.total : '';
  }

  function width(card) {
    if (card && card.kind === 'compare') return Math.min(WIDTH.compare, 190 * Math.max(2, card.items.length) + 40);
    return WIDTH[card && card.kind] || WIDTH.info;
  }

  /* What the screen reader hears when a card appears. */
  function label(card) {
    if (!card) return '';
    if (card.kind === 'research') return 'Research: ' + card.research.answer;
    if (card.kind === 'compare') return card.title + ': ' + card.items.map(function (i) { return i.title; }).join(', ');
    return card.title;
  }

  // ------------------------------------------------------------------ research (SPEC Part C §7)
  var CONFIDENCE = {
    high:   { text: 'High',   tone: 'ok' },
    medium: { text: 'Medium', tone: 'warn' },
    low:    { text: 'Low',    tone: 'bad' }
  };
  var KINDS = {
    official:  { text: 'official',  tone: 'ok' },
    reference: { text: 'reference', tone: '' },
    community: { text: 'community', tone: 'warn' }
  };

  function confidence(level) {
    return CONFIDENCE[String(level || '').toLowerCase()] || { text: 'Unknown', tone: 'bad' };
  }

  function kind(type) {
    return KINDS[type] || KINDS.reference;
  }

  /* One line under a source saying what its proof shows, and whether that's a warning. */
  function proofNote(s) {
    if (!s) return { text: '', tone: '' };
    if (!s.seen) return { text: 'Not opened during this search, so it’s unchecked.', tone: 'warn' };
    if (!s.allowed) return { text: 'A ' + s.type + ' source: outside your research settings.', tone: 'warn' };
    switch (s.proof) {
      case 'waiting': return { text: 'Taking a screenshot of the passage…', tone: '', busy: true };
      case 'failed':  return { text: 'No screenshot: ' + (s.error || 'the page couldn’t be shown') + '.', tone: 'warn' };
      case 'done':
        if (!s.found) return { text: 'Couldn’t find the quoted passage on the page. This is the top of it.', tone: 'warn' };
        if (s.partial) return { text: 'Part of the quote matched, and is highlighted.', tone: '' };
        return { text: 'The passage is highlighted.', tone: 'ok' };
    }
    return { text: '', tone: '' };          // screenshots are off in Settings
  }

  var INFERENCE = /^\s*(\(?\s*inference\s*\)?\s*[:\-–—]\s*|\(\s*inference\s*\)\s*)/i;

  /* "Inference: x" / "(inference) x" -> { text: 'x', inference: true } */
  function point(line) {
    var s = String(line || '');
    var m = s.match(INFERENCE);
    if (m) return { text: s.slice(m[0].length).trim(), inference: true };
    if (/\(inference\)\s*$/i.test(s)) return { text: s.replace(/\s*\(inference\)\s*$/i, ''), inference: true };
    return { text: s.trim(), inference: false };
  }

  var api = { HIDE_MS: HIDE_MS, blocks: blocks, runs: runs, factText: factText, safeImage: safeImage, domain: domain,
              withImage: withImage, withProof: withProof, hideIn: hideIn, hoverAt: hoverAt, position: position, width: width,
              label: label, confidence: confidence, kind: kind, proofNote: proofNote, point: point };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.CardModel = api;
})(this);
