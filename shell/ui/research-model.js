// Pure helpers for the research card (SPEC Part C §7): how confidence, source kinds and each proof's
// state read, which breakdown lines are inference, and how a proof that arrives later updates the
// card. No DOM, so it runs under `node --test` (research-model.test.js).
(function (root) {
  'use strict';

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

  /* A proof arrived: the card with that source replaced. Ignores proofs for an older card. */
  function withProof(card, ev) {
    if (!card || !ev || ev.card !== card.id || !card.sources || !card.sources[ev.index] || !ev.source) return card;
    var sources = card.sources.slice();
    sources[ev.index] = ev.source;
    var next = {};
    for (var k in card) next[k] = card[k];
    next.sources = sources;
    return next;
  }

  /* Only images the core made: never a remote address. */
  function safeImage(src) {
    return typeof src === 'string' && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(src) ? src : '';
  }

  function domain(url) {
    var m = String(url || '').match(/^https?:\/\/(?:www\.)?([^/:?#]+)/i);
    return m ? m[1].toLowerCase() : '';
  }

  var api = { confidence: confidence, kind: kind, proofNote: proofNote, point: point, withProof: withProof,
              safeImage: safeImage, domain: domain };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ResearchModel = api;
})(this);
