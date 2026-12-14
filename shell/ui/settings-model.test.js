'use strict';
const test = require('node:test');
const assert = require('node:assert');
const M = require('./settings-model.js');

const key = (code, keyName, mods = {}) => ({ code, key: keyName, ctrlKey: false, altKey: false, shiftKey: false, metaKey: false, ...mods });

test('all fifteen screens, in the wizard order from SPEC Part E', () => {
  assert.strictEqual(M.SECTIONS.length, 15);
  assert.deepStrictEqual(M.wizardSteps().slice(0, 3), ['welcome', 'assistant', 'mic']);
  assert.strictEqual(M.wizardSteps().at(-1), 'done');
  assert.deepStrictEqual(M.SECTIONS.filter((s) => s.locked).map((s) => s.id), ['safety', 'vault']);
  assert.ok(!M.settingsSections().some((s) => s.id === 'done'));
});

test('shortcuts are captured in the core’s spelling', () => {
  assert.deepStrictEqual(M.comboFromKey(key('Space', ' ', { ctrlKey: true })), { combo: 'Ctrl+Space' });
  assert.deepStrictEqual(M.comboFromKey(key('KeyK', 'K', { ctrlKey: true, shiftKey: true })), { combo: 'Ctrl+Shift+K' });
  assert.deepStrictEqual(M.comboFromKey(key('Space', ' ', { altKey: true, shiftKey: true })), { combo: 'Alt+Shift+Space' });
  assert.deepStrictEqual(M.comboFromKey(key('Digit5', '%', { ctrlKey: true, shiftKey: true })), { combo: 'Ctrl+Shift+5' });
  assert.deepStrictEqual(M.comboFromKey(key('Backquote', '`', { metaKey: true })), { combo: 'Win+`' });
  assert.deepStrictEqual(M.comboFromKey(key('F13', 'F13')), { combo: 'F13' });
});

test('shortcut capture works without a scan code (on-screen keyboards, remote desktop)', () => {
  assert.deepStrictEqual(M.comboFromKey(key('', 'j', { ctrlKey: true, altKey: true, keyCode: 74 })), { combo: 'Ctrl+Alt+J' });
  assert.deepStrictEqual(M.comboFromKey(key('', 'F15', { keyCode: 126 })), { combo: 'F15' });
  assert.ok(M.comboFromKey(key('', 'ArrowLeft', { ctrlKey: true, keyCode: 37 })).error);
});

test('shortcut capture waits for the main key and refuses plain keys', () => {
  assert.deepStrictEqual(M.comboFromKey(key('ControlLeft', 'Control', { ctrlKey: true })), { pending: true });
  assert.ok(M.comboFromKey(key('KeyA', 'a')).error);
  assert.ok(M.comboFromKey(key('KeyA', 'A', { shiftKey: true })).error);
  assert.ok(M.comboFromKey(key('ArrowLeft', 'ArrowLeft', { ctrlKey: true })).error);
});

test('the SPEC defaults have one close pair: thinking and error', () => {
  // SPEC H2 asks for clearly different brightness, but its own violet and red are equally bright
  // (error also shakes, so motion tells them apart). Reported; warnings only cover your own changes.
  const defaults = { thinking: '#A47CFF', confirm: '#FFB547', error: '#FF5C5C', done: '#45F29A' };
  assert.deepStrictEqual(M.closeInBrightness(defaults), [{ a: 'thinking', b: 'error' }]);
  assert.deepStrictEqual(M.closeInBrightness(defaults, defaults), []);
  assert.deepStrictEqual(M.closeInBrightness({ ...defaults, confirm: '#FF5D5D' }, defaults),
    [{ a: 'thinking', b: 'confirm' }, { a: 'confirm', b: 'error' }]);   // a red as bright as both
});

test('colours of similar brightness are flagged', () => {
  assert.deepStrictEqual(M.closeInBrightness({ a: '#FF0000', b: '#FF0505' }), [{ a: 'a', b: 'b' }]);
  assert.ok(M.luminance('#FFFFFF') > 0.99 && M.luminance('#000000') === 0);
  assert.ok(M.isHex('#38E1FF') && !M.isHex('cyan') && !M.isHex('#38E1F'));
});

test('the meter reads in decibels', () => {
  assert.strictEqual(M.meterPos(0), 0);
  assert.strictEqual(M.meterPos(1), 1);
  assert.strictEqual(M.meterPos(0.0001), 0);                // -80 dB: below the floor
  assert.ok(M.meterPos(0.0003) > 0.05);                     // a quiet room (-70 dB) still shows
  assert.ok(Math.abs(M.meterPos(0.01122) - 0.5) < 0.01);    // -39 dB: halfway, about normal speech
});

test('dotted lookups', () => {
  assert.strictEqual(M.get({ orb: { state_colours: { done: '#45F29A' } } }, 'orb.state_colours.done'), '#45F29A');
  assert.strictEqual(M.get({}, 'orb.style'), undefined);
});
