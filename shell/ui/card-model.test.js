'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const M = require('./card-model.js');

test('the body draws a small markdown subset as text runs, never HTML', () => {
  const b = M.blocks('Light **noise-cancelling** headphones\nwith a *35-hour* battery.\n\n- Comfy\n- Bass is **light**\n\n<img src=x onerror=alert(1)>');
  assert.equal(b.length, 3);
  assert.deepEqual(b[0], { type: 'p', runs: [{ text: 'Light ' }, { text: 'noise-cancelling', b: true },
    { text: ' headphones with a ' }, { text: '35-hour', i: true }, { text: ' battery.' }] });
  assert.deepEqual(b[1], { type: 'ul', items: [[{ text: 'Comfy' }], [{ text: 'Bass is ' }, { text: 'light', b: true }]] });
  assert.deepEqual(b[2], { type: 'p', runs: [{ text: '<img src=x onerror=alert(1)>' }] });   // drawn as text
  assert.deepEqual(M.blocks(''), []);
  assert.deepEqual(M.runs('2 * 3 = 6'), [{ text: '2 * 3 = 6' }]);
});

test('facts read as one short line each', () => {
  assert.equal(M.factText({ label: 'Price', value: '£79' }), 'Price £79');
  assert.equal(M.factText({ label: '', value: 'amazon.co.uk' }), 'amazon.co.uk');
});

test('a picture arriving updates only its own card and item', () => {
  const card = { id: 4, image: '', image_state: 'loading', items: [{ image_state: 'loading' }, { image_state: 'loading' }] };
  const own = M.withImage(card, { id: 4, item: -1, image: 'data:image/jpeg;base64,AA', state: 'done' });
  assert.equal(own.image_state, 'done');
  assert.equal(card.image_state, 'loading');                              // the old card isn't changed
  const item = M.withImage(card, { id: 4, item: 1, image: '', state: 'failed' });
  assert.equal(item.items[1].image_state, 'failed');
  assert.equal(item.items[0].image_state, 'loading');
  assert.equal(M.withImage(card, { id: 3, item: -1, state: 'done' }), card);   // another card's picture
  assert.equal(M.withImage(card, { id: 4, item: 7, state: 'done' }), card);
});

test('a proof updates only its own research card and source', () => {
  const card = { id: 3, kind: 'research', research: { answer: 'x', sources: [{ proof: 'waiting' }, { proof: 'waiting' }] } };
  const next = M.withProof(card, { id: 3, index: 1, source: { proof: 'done', found: true } });
  assert.equal(next.research.sources[1].proof, 'done');
  assert.equal(next.research.sources[0].proof, 'waiting');
  assert.equal(card.research.sources[1].proof, 'waiting');
  assert.equal(M.withProof(card, { id: 2, index: 1, source: {} }), card);
  assert.equal(M.withProof(card, { id: 3, index: 9, source: {} }), card);
  assert.equal(M.withProof({ id: 3, kind: 'info' }, { id: 3, index: 0, source: {} }).kind, 'info');
});

test('it stays while pinned, hovered or used from the keyboard, else hides after about 20 s', () => {
  const shown = { shownAt: 1000 };
  assert.equal(M.hideIn(shown, 1000), M.HIDE_MS);
  assert.equal(M.hideIn(shown, 1000 + M.HIDE_MS + 5), 0);
  assert.equal(M.hideIn({ ...shown, pinned: true }, 1e9), null);
  assert.equal(M.hideIn({ ...shown, hovered: true }, 1e9), null);
  assert.equal(M.hideIn({ ...shown, focused: true }, 1e9), null);
  assert.ok(M.HIDE_MS > 6000, 'longer than the message box');
});

test('a pointer resting where the card opens is not a hover; moving over it is', () => {
  let h = M.hoverAt(null, 500, 400);
  assert.deepEqual(h, { seen: '500,400', hovered: false });
  assert.equal(M.hoverAt(h.seen, 500, 400).hovered, false, 'same spot: a re-sent event, not a move');
  assert.equal(M.hoverAt(h.seen, 503, 401).hovered, true);
  assert.equal(M.hoverAt(h.seen, 503, 401).seen, '500,400');
});

test('history position, width by kind, and what a screen reader hears', () => {
  assert.equal(M.position({ pos: 3, total: 7 }), '3 / 7');
  assert.equal(M.position({ pos: 1, total: 1 }), '');
  assert.equal(M.width({ kind: 'info' }), 440);
  assert.ok(M.width({ kind: 'compare', items: [1, 2, 3, 4] }) > M.width({ kind: 'compare', items: [1, 2] }));
  assert.equal(M.label({ kind: 'compare', title: 'Headphones', items: [{ title: 'Sony' }, { title: 'Bose' }] }),
    'Headphones: Sony, Bose');
  assert.equal(M.label({ kind: 'research', research: { answer: '42' } }), 'Research: 42');
});

test('confidence and source kinds read plainly, with a tone', () => {
  assert.deepEqual(M.confidence('HIGH'), { text: 'High', tone: 'ok' });
  assert.equal(M.confidence('low').tone, 'bad');
  assert.equal(M.confidence('certain').text, 'Unknown');
  assert.equal(M.kind('community').tone, 'warn');
  assert.equal(M.kind('blog').text, 'reference');
});

test('each proof state says what the screenshot does and doesn’t show', () => {
  const base = { seen: true, allowed: true, type: 'official' };
  assert.match(M.proofNote({ ...base, seen: false }).text, /unchecked/);
  assert.match(M.proofNote({ ...base, allowed: false, type: 'community' }).text, /community source/);
  assert.ok(M.proofNote({ ...base, proof: 'waiting' }).busy);
  assert.equal(M.proofNote({ ...base, proof: 'done', found: true }).tone, 'ok');
  assert.match(M.proofNote({ ...base, proof: 'done', found: true, partial: true }).text, /Part of the quote/);
  const missing = M.proofNote({ ...base, proof: 'done', found: false });
  assert.equal(missing.tone, 'warn');
  assert.match(missing.text, /Couldn’t find/);
  assert.match(M.proofNote({ ...base, proof: 'failed', error: 'the page didn’t load' }).text, /didn’t load/);
  assert.equal(M.proofNote({ ...base, proof: 'off' }).text, '');
});

test('inference is picked out of breakdown lines however it’s written', () => {
  assert.deepEqual(M.point('Inference: he is in his twenties'), { text: 'he is in his twenties', inference: true });
  assert.deepEqual(M.point('(inference) older than Yasuo'), { text: 'older than Yasuo', inference: true });
  assert.deepEqual(M.point('Looks young in the art (inference)'), { text: 'Looks young in the art', inference: true });
  assert.deepEqual(M.point('Released in 2021'), { text: 'Released in 2021', inference: false });
});

test('only images the core made are shown', () => {
  assert.equal(M.safeImage('data:image/jpeg;base64,AAAA'), 'data:image/jpeg;base64,AAAA');
  assert.equal(M.safeImage('https://evil.example/x.jpg'), '');
  assert.equal(M.safeImage('data:text/html;base64,AAAA'), '');
  assert.equal(M.safeImage('data:image/svg+xml;base64,AAAA'), '');
  assert.equal(M.domain('https://www.Leagueoflegends.com/en-gb/champions/yone/'), 'leagueoflegends.com');
});
