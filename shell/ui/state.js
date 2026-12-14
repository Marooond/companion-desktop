/*
 * What the overlay shows, worked out from the core's events (SPEC Part H2/H4).
 * Pure functions: reduce(state, event, now) -> state, and view(state, now, opts) -> what to draw.
 * No DOM, so it runs under `node --test`.
 */
(function (root) {
  'use strict';

  var FLASH_MS = 1500;            // done / error flash, then back to the underlying state
  var MAX_LINES = 4;

  function create() {
    return {
      voice: 'idle',              // idle | listening | thinking | speaking (from the core's voice loop)
      busy: false,                // a command is running
      shape: 'orb',               // shape for the running command
      flash: null,                // { state, shape, until }
      lines: [],                  // [{ kind: you|reply|notice, text, tone: ''|ok|warn|bad }]
      changedAt: 0,
      typing: false,
      core: 'starting',           // starting | up | down | failed
      review: false,              // a Review & Confirm card is waiting for a click
      dismissed: false
    };
  }

  function copy(s) {
    var o = {}; for (var k in s) o[k] = s[k];
    o.lines = s.lines.slice();
    return o;
  }

  function say(s, now, line, newTurn) {
    if (newTurn) s.lines = [];
    s.lines.push(line);
    if (s.lines.length > MAX_LINES) s.lines = s.lines.slice(-MAX_LINES);
    s.changedAt = now;
    s.dismissed = false;
  }

  var TONE = { done: 'ok', needs_attention: 'warn', needs_claude: '', question: '', failed: 'bad', refused: 'bad',
               needs_confirmation: 'warn' };

  function reduce(prev, ev, now) {
    var s = copy(prev);
    switch (ev.ev) {
      case 'ready':
        s.core = 'up';
        break;
      case 'state':
        s.voice = ev.state;
        if (ev.state === 'listening') { s.flash = null; }
        break;
      case 'transcript':
        say(s, now, { kind: 'you', text: ev.text, tone: '' }, true);
        break;
      case 'routed':
        s.busy = true;
        s.shape = ev.shape || 'orb';
        if (ev.input_mode !== 'voice') say(s, now, { kind: 'you', text: ev.text, tone: '' }, true);
        break;
      case 'researching':                         // Claude is searching the web: a passing status line
        s.shape = 'search';
        if (!s.lines.some(function (l) { return l.partial && l.text === ev.text; })) {
          say(s, now, { kind: 'notice', text: ev.text || 'Searching the web…', tone: '', partial: true }, false);
        }
        break;
      case 'reply_partial':                       // Claude's first words, while the rest is on its way
        say(s, now, { kind: 'reply', text: ev.text, tone: '', partial: true }, false);
        break;
      case 'outcome': {
        s.busy = false;
        // "thanks" -> "Any time.", or Claude answering a question: a reply, not a verified action
        var chat = ev.intent === 'dismiss' || (!!ev.chat && ev.status === 'done');
        var tone = chat || (ev.status === 'done' && !ev.verified) ? '' : (TONE[ev.status] || '');
        while (s.lines.length && s.lines[s.lines.length - 1].partial) s.lines.pop();
        say(s, now, { kind: 'reply', text: ev.message, tone: tone }, false);
        if (ev.display && ev.display !== ev.message) say(s, now, { kind: 'detail', text: ev.display, tone: '' }, false);
        if (chat) { /* no flash */ }
        else if (ev.status === 'done' && ev.verified) s.flash = { state: 'done', shape: 'check', until: now + FLASH_MS };
        else if (ev.status === 'failed' || ev.status === 'refused') s.flash = { state: 'error', shape: null, until: now + FLASH_MS };
        s.shape = 'orb';
        break;
      }
      case 'notice':
        say(s, now, { kind: 'notice', text: ev.text, tone: 'warn' }, false);
        break;
      case 'review_open':
        s.review = true;
        break;
      case 'review_closed':
        s.review = false;
        break;
      case 'hint':
        say(s, now, { kind: 'notice', text: ev.text, tone: '' }, false);
        break;
      case 'timer':
        say(s, now, { kind: 'reply', text: '⏰ ' + ev.text, tone: 'warn' }, true);
        break;
      case 'error':
        s.busy = false;
        say(s, now, { kind: 'notice', text: ev.text, tone: 'bad' }, false);
        s.flash = { state: 'error', shape: null, until: now + FLASH_MS };
        break;
      case 'core_down':
        s.core = 'down'; s.busy = false; s.voice = 'idle'; s.review = false;
        say(s, now, { kind: 'notice', text: ev.text, tone: 'warn' }, true);
        break;
      case 'core_failed':
        s.core = 'failed'; s.busy = false; s.voice = 'idle';
        say(s, now, { kind: 'notice', text: ev.text, tone: 'bad' }, true);
        break;
      case 'typing':
        s.typing = !!ev.on;
        if (ev.on) { s.dismissed = false; s.changedAt = now; }
        break;
      case 'dismiss':
        s.dismissed = true;
        break;
    }
    return s;
  }

  /* opts: { autoHideMs, hovering } */
  function view(s, now, opts) {
    opts = opts || {};
    var flash = s.flash && now < s.flash.until ? s.flash : null;
    var orb;
    if (s.voice === 'listening') orb = 'listening';            // the user is talking: always show it
    else if (flash) orb = flash.state;
    else if (s.core === 'failed') orb = 'error';
    else if (s.core !== 'up' || s.busy) orb = 'thinking';
    else if (s.review && s.voice !== 'speaking') orb = 'confirm';  // amber, slow: a card waits for you
    else orb = s.voice;

    var shape = flash && flash.shape ? flash.shape : ((s.busy || s.voice === 'speaking') ? s.shape :
      (orb === 'confirm' ? 'shield' : 'orb'));

    var autoHide = opts.autoHideMs == null ? 6000 : opts.autoHideMs;
    var active = s.voice === 'listening' || s.voice === 'speaking' || s.busy;
    var hasText = s.lines.length > 0;
    var listening = s.voice === 'listening';
    var open = s.typing || listening || (!s.dismissed && hasText &&
      (active || opts.hovering || s.core === 'failed' || autoHide <= 0 || now - s.changedAt < autoHide));

    return {
      orb: orb,
      shape: shape,
      // a follow-up right after a reply keeps the reply in view; text that had already gone stays gone
      lines: listening && (s.dismissed || now - s.changedAt >= autoHide) ? [] : s.lines,
      status: listening ? 'Listening…' : null,   // shown under the lines, so a click always gets an answer
      open: open,
      typing: s.typing,
      grown: open || orb !== 'idle',                           // the orb grows slightly while active
      animating: !!flash || open || orb !== 'idle'             // keep a timer running for flashes/auto-hide
    };
  }

  var api = { create: create, reduce: reduce, view: view, FLASH_MS: FLASH_MS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.OverlayState = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
