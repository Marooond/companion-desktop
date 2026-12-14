'use strict';
const test = require('node:test');
const assert = require('node:assert');
const M = require('./review-model.js');

const card = (extra = {}) => ({
  id: 'c1', version: 1, submit: 'Join', missing: [], hold: false, confirm_method: 'click',
  rows: [
    { id: 'f1', label: 'Full name', value: 'S••••••', masked: true, editable: true },
    { id: 'f4', label: 'Year of study', value: '3', masked: false, editable: true },
    { id: 'f5', label: 'Password', value: '', masked: false, editable: false }
  ],
  ...extra
});

test('Confirm stays off for a second after the card appears', () => {
  assert.deepStrictEqual(M.confirmState(card(), { now: 500, shownAt: 0 }), { enabled: false, reason: '', waitMs: 500 });
  assert.strictEqual(M.confirmState(card(), { now: 1000, shownAt: 0 }).enabled, true);
});

test('Confirm stays off while something is still needed, while editing and while sending', () => {
  const s = M.confirmState(card({ missing: ['I agree to the terms'] }), { now: 5000, shownAt: 0 });
  assert.strictEqual(s.enabled, false);
  assert.match(s.reason, /Still needed: “I agree to the terms”/);
  assert.strictEqual(M.confirmState(card(), { now: 5000, shownAt: 0, editing: true }).enabled, false);
  assert.strictEqual(M.confirmState(card(), { now: 5000, shownAt: 0, busy: 'Sending…' }).reason, 'Sending…');
  assert.strictEqual(M.confirmState(null, {}).enabled, false);
});

test('keys: Esc cancels; Ctrl+Enter confirms only when the hotkey is allowed and no hold is needed', () => {
  assert.strictEqual(M.keyAction({ key: 'Escape' }, card()), 'cancel');
  assert.strictEqual(M.keyAction({ key: 'Enter', ctrlKey: true }, card()), 'click-only');
  assert.strictEqual(M.keyAction({ key: 'Enter', ctrlKey: true }, card({ confirm_method: 'hotkey' })), 'confirm');
  assert.strictEqual(M.keyAction({ key: 'Enter', ctrlKey: true }, card({ confirm_method: 'hotkey', hold: true })), 'click-only');
  assert.strictEqual(M.keyAction({ key: 'Enter' }, card({ confirm_method: 'hotkey' })), null);
});

test('the button says what it will do', () => {
  assert.strictEqual(M.confirmLabel(card()), 'Confirm & Join');
  assert.strictEqual(M.confirmLabel(card({ hold: true, submit: 'Pay now' })), 'Hold to pay now');
  assert.strictEqual(M.confirmLabel(card({ submit: 'Continue to the next step of your application' })), 'Confirm & Submit');
  assert.match(M.hint(card()), /Click to confirm/);
  assert.match(M.hint(card({ confirm_method: 'hotkey' })), /Ctrl\+Enter/);
});

test('sources are labelled, guesses in amber', () => {
  assert.deepStrictEqual(M.source('saved'), { text: 'saved', tone: 'saved' });
  assert.deepStrictEqual(M.source('guessed'), { text: 'guessed', tone: 'warn' });
  assert.strictEqual(M.source('you').text, 'you typed');
  assert.strictEqual(M.source('').text, '');
});

test('edits: only what changed; a masked field left blank keeps its value; locked fields never', () => {
  assert.deepStrictEqual(M.edits(card(), { f1: '', f4: '3', f5: 'x' }), {});
  assert.deepStrictEqual(M.edits(card(), { f1: 'Samuel Rivers', f4: '2' }), { f1: 'Samuel Rivers', f4: '2' });
  assert.deepStrictEqual(M.edits(card(), { f4: '' }), { f4: '' });
});

test('hold progress', () => {
  assert.strictEqual(M.holdProgress(0), 0);
  assert.strictEqual(M.holdProgress(M.HOLD_MS / 2), 0.5);
  assert.strictEqual(M.holdProgress(99999), 1);
});
