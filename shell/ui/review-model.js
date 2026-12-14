// Pure helpers for the Review & Confirm card (SPEC Part D): when Confirm may be pressed, what the
// keys do, how each value's source is labelled and which edits to send. No DOM, so it runs under
// `node --test` (review-model.test.js). The core checks all of this again: these only keep the
// window honest about what will work.
(function (root) {
  'use strict';

  var CONFIRM_DELAY_MS = 1000;      // Confirm stays off this long after a card appears
  var HOLD_MS = 1500;               // money above your limit: hold Confirm this long

  var SOURCES = {
    saved:   { text: 'saved',         tone: 'saved' },
    said:    { text: 'you said',      tone: 'said' },
    you:     { text: 'you typed',     tone: 'said' },
    guessed: { text: 'guessed',       tone: 'warn' },
    'default': { text: 'default',     tone: '' },
    page:    { text: 'already there', tone: '' }
  };

  function source(name) {
    return SOURCES[name] || { text: '', tone: '' };
  }

  function confirmLabel(card) {
    if (!card) return 'Confirm';
    var what = (card.submit || 'Submit').replace(/\s+/g, ' ').trim();
    if (what.length > 22) what = 'Submit';
    return (card.hold ? 'Hold to ' : 'Confirm & ') + (card.hold ? what.toLowerCase() : what);
  }

  /* o: { now, shownAt, editing, busy } -> { enabled, reason, waitMs } */
  function confirmState(card, o) {
    o = o || {};
    if (!card) return { enabled: false, reason: '', waitMs: 0 };
    if (o.busy) return { enabled: false, reason: o.busy, waitMs: 0 };
    if (o.editing) return { enabled: false, reason: 'Save or discard your changes first.', waitMs: 0 };
    var missing = card.missing || [];
    if (missing.length) {
      var list = missing.slice(0, 3).map(function (m) { return '“' + m + '”'; }).join(', ');
      return { enabled: false, reason: 'Still needed: ' + list + (missing.length > 3 ? ' and more' : '') + '.', waitMs: 0 };
    }
    var wait = CONFIRM_DELAY_MS - ((o.now || 0) - (o.shownAt || 0));
    if (wait > 0) return { enabled: false, reason: '', waitMs: wait };
    return { enabled: true, reason: '', waitMs: 0 };
  }

  function hint(card) {
    if (card && card.hold) return 'Hold the button to send · Esc cancels';
    return card && card.confirm_method === 'hotkey' ? 'Ctrl+Enter confirms · Esc cancels' : 'Click to confirm · Esc cancels';
  }

  /* A key on the card: 'confirm', 'cancel', 'click-only' (Ctrl+Enter when only a click confirms) or null. */
  function keyAction(e, card) {
    if (!e) return null;
    if (e.key === 'Escape') return 'cancel';
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      if (card && card.hold) return 'click-only';
      return card && card.confirm_method === 'hotkey' ? 'confirm' : 'click-only';
    }
    return null;
  }

  /* What you changed in edit mode: { fieldId: newValue }. A masked field left blank keeps its value. */
  function edits(card, values) {
    var out = {};
    ((card && card.rows) || []).forEach(function (r) {
      if (!r.editable || !values || values[r.id] == null) return;
      var v = String(values[r.id]);
      if (r.masked) { if (v.trim() !== '') out[r.id] = v; return; }
      if (v !== (r.value || '')) out[r.id] = v;
    });
    return out;
  }

  /* Hold-to-confirm progress, 0..1. */
  function holdProgress(heldMs) {
    return Math.max(0, Math.min(1, (heldMs || 0) / HOLD_MS));
  }

  var api = {
    CONFIRM_DELAY_MS: CONFIRM_DELAY_MS, HOLD_MS: HOLD_MS, source: source, confirmLabel: confirmLabel,
    confirmState: confirmState, hint: hint, keyAction: keyAction, edits: edits, holdProgress: holdProgress
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ReviewModel = api;
})(this);
