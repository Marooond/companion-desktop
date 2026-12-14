'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const M = require('./research-model.js');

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

test('a proof updates only its own card and source', () => {
  const card = { id: 3, sources: [{ proof: 'waiting' }, { proof: 'waiting' }] };
  const next = M.withProof(card, { card: 3, index: 1, source: { proof: 'done', found: true } });
  assert.equal(next.sources[1].proof, 'done');
  assert.equal(next.sources[0].proof, 'waiting');
  assert.equal(card.sources[1].proof, 'waiting');                 // the old card isn't changed
  assert.equal(M.withProof(card, { card: 2, index: 1, source: {} }), card);   // an older card's proof
  assert.equal(M.withProof(card, { card: 3, index: 9, source: {} }), card);
});

test('only images the core made are shown', () => {
  assert.equal(M.safeImage('data:image/jpeg;base64,AAAA'), 'data:image/jpeg;base64,AAAA');
  assert.equal(M.safeImage('https://evil.example/x.jpg'), '');
  assert.equal(M.safeImage('data:text/html;base64,AAAA'), '');
  assert.equal(M.safeImage('data:image/svg+xml;base64,AAAA'), '');
  assert.equal(M.domain('https://www.Leagueoflegends.com/en-gb/champions/yone/'), 'leagueoflegends.com');
});
