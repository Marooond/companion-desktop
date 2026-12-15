// Pure helpers for the Settings window (no DOM): shortcut capture, colour checks, the mic meter's
// scale, and the list of screens. Tested with `node --test` (settings-model.test.js).
(function (root) {
  'use strict';

  // The screens, in wizard order (SPEC Part E). `locked`: only changeable here, by a click.
  var SECTIONS = [
    { id: 'welcome',     title: 'Welcome & privacy',   short: 'Welcome' },
    { id: 'assistant',   title: 'Name & wake word',    short: 'Name & wake word' },
    { id: 'mic',         title: 'Mic & speaker',       short: 'Mic & speaker' },
    { id: 'voice',       title: 'Voice',               short: 'Voice' },
    { id: 'orb',         title: 'Orb appearance',      short: 'Orb' },
    { id: 'box',         title: 'Message box',         short: 'Message box' },
    { id: 'personality', title: 'Personality',         short: 'Personality' },
    { id: 'brain',       title: 'Brain',               short: 'Brain' },
    { id: 'monitors',    title: 'Monitors',            short: 'Monitors' },
    { id: 'safety',      title: 'Safety',              short: 'Safety', locked: true },
    { id: 'vault',       title: 'Personal details',    short: 'Personal details', locked: true },
    { id: 'apps',        title: 'Apps & accounts',     short: 'Apps' },
    { id: 'research',    title: 'Research',            short: 'Research' },
    { id: 'performance', title: 'Performance & startup', short: 'Performance' },
    { id: 'done',        title: 'All set',             short: 'Done', wizardOnly: true }
  ];

  // ------------------------------------------------------------------ shortcuts
  var NAMED = { ' ': 'Space', Spacebar: 'Space', Enter: 'Enter', Tab: 'Tab', Escape: 'Esc', Insert: 'Insert',
                Pause: 'Pause', ScrollLock: 'ScrollLock', '`': '`' };
  var CODE_NAMED = { Space: 'Space', Backquote: '`', Enter: 'Enter', Tab: 'Tab', Insert: 'Insert', Pause: 'Pause',
                     ScrollLock: 'ScrollLock' };
  var MODIFIER_KEYS = { Control: 1, Shift: 1, Alt: 1, Meta: 1, OS: 1, AltGraph: 1 };

  function fromKeyCode(k) {
    if (k >= 65 && k <= 90) return String.fromCharCode(k);
    if (k >= 48 && k <= 57) return String(k - 48);
    if (k >= 112 && k <= 135) return 'F' + (k - 111);
    return { 32: 'Space', 192: '`', 13: 'Enter', 9: 'Tab', 45: 'Insert', 19: 'Pause', 145: 'ScrollLock' }[k] || null;
  }

  // A key press -> { combo: 'Ctrl+Shift+K' } | { pending: true } (only modifiers so far) | { error }
  function comboFromKey(e) {
    if (MODIFIER_KEYS[e.key]) return { pending: true };
    var key = null, code = e.code || '';
    if (/^Key[A-Z]$/.test(code)) key = code.slice(3);
    else if (/^Digit[0-9]$/.test(code)) key = code.slice(5);
    else if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) key = code;
    else if (CODE_NAMED[code]) key = CODE_NAMED[code];
    else if (NAMED[e.key]) key = NAMED[e.key];
    // Some input (on-screen keyboards, remote desktop, key remappers) has no scan code, so no
    // e.code; the virtual-key code is always there.
    if (!key && !code) key = fromKeyCode(e.keyCode);
    if (!key) return { error: "That key can't be used for a shortcut. Try a letter, a number, Space or an F key." };
    var parts = [];
    if (e.ctrlKey) parts.push('Ctrl');
    if (e.altKey) parts.push('Alt');
    if (e.shiftKey) parts.push('Shift');
    if (e.metaKey) parts.push('Win');
    var solo = /^F(1[3-9]|2[0-4])$/.test(key) || key === 'Pause' || key === 'ScrollLock';
    if (!(e.ctrlKey || e.altKey || e.metaKey) && !solo) {
      return { error: 'Hold Ctrl, Alt or Win with it, or that key would stop working in every other app.' };
    }
    parts.push(key);
    return { combo: parts.join('+') };
  }

  // ------------------------------------------------------------------ colours
  function hexToRgb(h) { var n = parseInt(String(h).replace('#', ''), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }

  // WCAG relative luminance, 0 (black) .. 1 (white)
  function luminance(hex) {
    return hexToRgb(hex).map(function (c) {
      c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    }).reduce(function (sum, c, i) { return sum + c * [0.2126, 0.7152, 0.0722][i]; }, 0);
  }

  // SPEC H2: the state colours must differ in brightness, not just hue, so they work for
  // colour-blind users. Returns the pairs that are too close: [{a, b}] (names). With `defaults`,
  // only pairs involving a colour you changed count (the shipped defaults are a known quantity).
  var MIN_GAP = 0.06;
  function closeInBrightness(colours, defaults) {
    var names = Object.keys(colours), out = [];
    var changed = function (n) { return !defaults || String(colours[n]).toUpperCase() !== String(defaults[n]).toUpperCase(); };
    for (var i = 0; i < names.length; i++) for (var j = i + 1; j < names.length; j++) {
      if (!changed(names[i]) && !changed(names[j])) continue;
      if (Math.abs(luminance(colours[names[i]]) - luminance(colours[names[j]])) < MIN_GAP) out.push({ a: names[i], b: names[j] });
    }
    return out;
  }

  function isHex(s) { return /^#[0-9a-fA-F]{6}$/.test(String(s || '')); }

  // ------------------------------------------------------------------ mic meter
  // RMS (0..1) -> meter position (0..1) on a decibel scale, which is how loud things feel.
  // The floor sits below a quiet room (about -70 dB), so a working mic always shows a sliver.
  var METER_FLOOR_DB = -78;
  function meterPos(rms) {
    if (!(rms > 0)) return 0;
    var db = 20 * Math.log10(rms);
    return Math.max(0, Math.min(1, (db - METER_FLOOR_DB) / -METER_FLOOR_DB));
  }

  // ------------------------------------------------------------------ small helpers
  function get(obj, key) {
    return String(key).split('.').reduce(function (n, k) { return n && typeof n === 'object' ? n[k] : undefined; }, obj);
  }

  // ------------------------------------------------------------------ the browser helper
  /* What Settings › Apps says about the browser helper: { text, kind, step } where step is
   * 'build' (not built), 'setup' (not set up), 'load' (set up, extension not loaded yet) or 'done'. */
  function helperStatus(st) {
    st = st || {};
    var on = st.connected || [];
    if (on.length) return { text: 'Connected in ' + on.join(' and ') + '.', kind: 'ok', step: 'done' };
    if (st.installed) return { text: 'Set up. Waiting for the extension to be loaded in your browser.', kind: 'warn', step: 'load' };
    if (st.built === false) return { text: 'Not built yet: run npm run build in the shell folder.', kind: 'bad', step: 'build' };
    return { text: 'Not set up. Browsing uses Windows’ accessibility interface, with less detail.', kind: '', step: 'setup' };
  }

  function wizardSteps() { return SECTIONS.map(function (s) { return s.id; }); }
  function settingsSections() { return SECTIONS.filter(function (s) { return !s.wizardOnly; }); }

  var api = { SECTIONS: SECTIONS, comboFromKey: comboFromKey, luminance: luminance, closeInBrightness: closeInBrightness,
              isHex: isHex, meterPos: meterPos, get: get, wizardSteps: wizardSteps, settingsSections: settingsSections,
              MIN_GAP: MIN_GAP, helperStatus: helperStatus };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.SettingsModel = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
