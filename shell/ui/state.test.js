// Run with: node --test shell/ui
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const S = require('./state.js');

function run(events, start) {
  let s = start || S.create();
  let t = 1000;
  for (const ev of events) { s = S.reduce(s, ev, t); t += 10; }
  return { s, t };
}
const READY = { ev: 'ready' };

test('starts as thinking until the core is ready', () => {
  assert.equal(S.view(S.create(), 0).orb, 'thinking');
  const { s, t } = run([READY]);
  assert.equal(S.view(s, t).orb, 'idle');
  assert.equal(S.view(s, t).open, false);
});

test('a voice turn: listening, thinking, done flash with a check, speaking, idle', () => {
  let { s, t } = run([READY, { ev: 'state', state: 'listening' }]);
  assert.equal(S.view(s, t).orb, 'listening');
  ({ s, t } = run([{ ev: 'state', state: 'thinking' }, { ev: 'transcript', text: 'volume 30' },
    { ev: 'routed', text: 'volume 30', shape: 'play', input_mode: 'voice' }], s));
  let v = S.view(s, t);
  assert.equal(v.orb, 'thinking');
  assert.equal(v.shape, 'play');
  assert.deepEqual(v.lines.map(l => l.text), ['volume 30']);
  ({ s, t } = run([{ ev: 'outcome', status: 'done', message: 'Volume 30.', verified: true, input_mode: 'voice' },
    { ev: 'state', state: 'speaking' }], s));
  v = S.view(s, t);
  assert.equal(v.orb, 'done');
  assert.equal(v.shape, 'check');
  assert.equal(v.lines[1].tone, 'ok');
  v = S.view(s, t + S.FLASH_MS + 1);
  assert.equal(v.orb, 'speaking');                 // after the flash: back to what the voice is doing
  assert.equal(v.open, true);                      // stays open while speaking
});

test('typed commands show what you typed', () => {
  const { s, t } = run([READY, { ev: 'routed', text: 'open notepad', shape: 'orb', input_mode: 'text' }]);
  assert.deepEqual(S.view(s, t).lines, [{ kind: 'you', text: 'open notepad', tone: '' }]);
});

test('a new turn replaces the old conversation lines', () => {
  const { s, t } = run([READY,
    { ev: 'routed', text: 'one', input_mode: 'text' }, { ev: 'outcome', status: 'done', message: 'A', verified: true },
    { ev: 'routed', text: 'two', input_mode: 'text' }]);
  assert.deepEqual(S.view(s, t).lines.map(l => l.text), ['two']);
});

test('failures flash red; unverified success is not shown as verified', () => {
  let { s, t } = run([READY, { ev: 'routed', text: 'x' }, { ev: 'outcome', status: 'failed', message: 'No.' }]);
  assert.equal(S.view(s, t).orb, 'error');
  assert.equal(S.view(s, t).lines[1].tone, 'bad');
  ({ s, t } = run([READY, { ev: 'routed', text: 'x' }, { ev: 'outcome', status: 'done', message: 'Maybe.', verified: false }]));
  assert.equal(S.view(s, t).orb, 'idle');
  assert.equal(S.view(s, t).lines[1].tone, '');
});

test('the box hides itself after the auto-hide time, unless hovered', () => {
  const { s, t } = run([READY, { ev: 'routed', text: 'x', input_mode: 'text' }, { ev: 'outcome', status: 'done', message: 'Done.', verified: true }]);
  assert.equal(S.view(s, t, { autoHideMs: 6000 }).open, true);
  assert.equal(S.view(s, t + 7000, { autoHideMs: 6000 }).open, false);
  assert.equal(S.view(s, t + 7000, { autoHideMs: 6000, hovering: true }).open, true);
});

test('dismissing closes it until something new happens', () => {
  let { s, t } = run([READY, { ev: 'notice', text: 'Hi' }, { ev: 'dismiss' }]);
  assert.equal(S.view(s, t).open, false);
  ({ s, t } = run([{ ev: 'notice', text: 'Again' }], s));
  assert.equal(S.view(s, t).open, true);
});

test('listening always wins over a flash', () => {
  const { s, t } = run([READY, { ev: 'routed', text: 'x' }, { ev: 'outcome', status: 'failed', message: 'No.' },
    { ev: 'state', state: 'listening' }]);
  assert.equal(S.view(s, t).orb, 'listening');
});

test('core trouble is visible and explained', () => {
  let { s, t } = run([READY, { ev: 'core_down', text: 'Restarting…' }]);
  assert.equal(S.view(s, t).orb, 'thinking');
  assert.equal(S.view(s, t).lines[0].text, 'Restarting…');
  ({ s, t } = run([{ ev: 'core_failed', text: 'It keeps stopping.' }], s));
  assert.equal(S.view(s, t + 60000).orb, 'error');
  assert.equal(S.view(s, t + 60000).open, true);   // a failure message doesn't vanish on its own
});

test('typing keeps the box open and the orb grown', () => {
  const { s, t } = run([READY, { ev: 'typing', on: true }]);
  const v = S.view(s, t + 60000);
  assert.equal(v.open, true);
  assert.equal(v.grown, true);
});

test('only the last few lines are kept', () => {
  const evs = [READY, { ev: 'routed', text: 'x', input_mode: 'text' }];
  for (let i = 0; i < 10; i++) evs.push({ ev: 'notice', text: 'n' + i });
  const { s, t } = run(evs);
  assert.equal(S.view(s, t).lines.length, 4);
  assert.equal(S.view(s, t).lines[3].text, 'n9');
});

test('small talk is a plain reply: no check mark, no green flash', () => {
  const { s, t } = run([READY, { ev: 'routed', text: 'thanks', input_mode: 'text' },
    { ev: 'outcome', status: 'done', message: 'Any time.', verified: true, intent: 'dismiss' }]);
  const v = S.view(s, t);
  assert.equal(v.orb, 'idle');
  assert.equal(v.lines[1].tone, '');
});

test('hints are neutral, notices are warnings', () => {
  const { s, t } = run([READY, { ev: 'hint', text: 'Hi.' }, { ev: 'notice', text: "I didn't hear anything." }]);
  assert.deepEqual(S.view(s, t).lines.map(l => l.tone), ['', 'warn']);
});

test('listening says so; a follow-up keeps the reply, a later press starts clean', () => {
  let { s, t } = run([READY, { ev: 'state', state: 'listening' }]);
  let v = S.view(s, t);
  assert.equal(v.open, true);
  assert.equal(v.status, 'Listening…');
  assert.deepEqual(v.lines, []);

  ({ s, t } = run([READY, { ev: 'routed', text: 'x', input_mode: 'voice' },
    { ev: 'outcome', status: 'done', message: 'Done.', verified: true }, { ev: 'state', state: 'speaking' },
    { ev: 'state', state: 'listening' }]));
  v = S.view(s, t);
  assert.deepEqual(v.lines.map(l => l.text), ['Done.']);           // follow-up window: reply still shown
  assert.equal(v.status, 'Listening…');

  s = S.reduce(s, { ev: 'state', state: 'idle' }, t + 100);
  s = S.reduce(s, { ev: 'state', state: 'listening' }, t + 60000);   // the hotkey, a minute later
  v = S.view(s, t + 60000, { autoHideMs: 6000 });
  assert.deepEqual(v.lines, []);
  assert.equal(v.orb, 'listening');
});

test("Claude's first words show at once and are replaced by the final reply", () => {
  let { s, t } = run([READY, { ev: 'routed', text: 'what is a lemur', input_mode: 'text' },
    { ev: 'reply_partial', text: 'A small primate.' }]);
  assert.deepEqual(S.view(s, t).lines.map(l => l.text), ['what is a lemur', 'A small primate.']);
  ({ s, t } = run([{ ev: 'outcome', status: 'done', message: 'A small primate.', verified: false, chat: true,
    display: 'A small primate.\nThey live in Madagascar.' }], s));
  const v = S.view(s, t);
  assert.deepEqual(v.lines.map(l => [l.kind, l.text]),
    [['you', 'what is a lemur'], ['reply', 'A small primate.'], ['detail', 'A small primate.\nThey live in Madagascar.']]);
  assert.equal(v.orb, 'idle');                     // an answer, not an action: no flash
});

test('a chat reply that failed still shows red; a question has no tone', () => {
  let { s, t } = run([READY, { ev: 'routed', text: 'x' }, { ev: 'outcome', status: 'failed', message: 'No key.', chat: true }]);
  assert.equal(S.view(s, t).lines[1].tone, 'bad');
  assert.equal(S.view(s, t).orb, 'error');
  ({ s, t } = run([READY, { ev: 'routed', text: 'x' }, { ev: 'outcome', status: 'question', message: 'Which one?', chat: true }]));
  assert.equal(S.view(s, t).lines[1].tone, '');
  assert.equal(S.view(s, t).orb, 'idle');
});

test('a Review card waiting turns the orb amber with a shield until it closes', () => {
  let { s, t } = run([{ ev: 'ready' }, { ev: 'routed', text: 'fill in this form', shape: 'orb' },
    { ev: 'review_open' },
    { ev: 'outcome', status: 'needs_confirmation', message: 'Check the card, then confirm.', verified: false }]);
  let v = S.view(s, t + 100);
  assert.equal(v.orb, 'confirm');
  assert.equal(v.shape, 'shield');
  assert.equal(s.lines.at(-1).tone, 'warn');
  s = S.reduce(s, { ev: 'review_closed' }, t + 200);
  assert.equal(S.view(s, t + 300).orb, 'idle');
});

test('a web search shows the search shape and a status line that the answer replaces', () => {
  let s = S.create();
  s = S.reduce(s, { ev: 'ready' }, 0);
  s = S.reduce(s, { ev: 'routed', text: 'how old is yone', shape: 'orb', input_mode: 'text' }, 1);
  s = S.reduce(s, { ev: 'researching', text: 'Searching the web…' }, 2);
  s = S.reduce(s, { ev: 'researching', text: 'Searching the web…' }, 3);
  assert.equal(s.shape, 'search');
  assert.equal(s.lines.filter((l) => l.text === 'Searching the web…').length, 1);
  s = S.reduce(s, { ev: 'outcome', status: 'done', message: 'Not officially stated.', verified: false, chat: true }, 4);
  assert.ok(!s.lines.some((l) => l.text === 'Searching the web…'));
  assert.equal(s.lines[s.lines.length - 1].text, 'Not officially stated.');
});
