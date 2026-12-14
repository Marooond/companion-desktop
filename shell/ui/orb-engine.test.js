// Unit tests for the pure parts of the orb engine (shapes and particle budget).
// The drawing itself is checked by eye with screenshots; see README › Developing.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const OrbRenderer = require('../../orb/orb-engine.js');
const { generate, particleBudget, GEM, PERF, STYLES } = OrbRenderer._internals;

test('every style, state, shape and mode is listed', () => {
  assert.deepStrictEqual(OrbRenderer.STYLES, ['nebula', 'shapeshifter', 'helix', 'crystal', 'dot']);
  assert.deepStrictEqual(OrbRenderer.STATES, ['idle', 'listening', 'thinking', 'speaking', 'confirm', 'error', 'done']);
  assert.deepStrictEqual(OrbRenderer.SHAPES, ['orb', 'play', 'mail', 'search', 'check', 'shield']);
  assert.deepStrictEqual(OrbRenderer.PERFORMANCE, ['eco', 'balanced', 'max']);
});

test('the particle budget never exceeds the performance mode', () => {
  for (const mode of Object.keys(PERF)) for (const style of Object.keys(STYLES)) for (const r of [0, 20, 32, 60, 120, 400]) {
    const n = particleBudget(mode, style, r);
    assert.ok(n <= Math.round(PERF[mode].particles * STYLES[style].density) || n <= 64, `${mode}/${style}/${r}: ${n}`);
    assert.ok(n >= 36, `${mode}/${style}/${r}: ${n}`);
  }
});

test('a small orb gets fewer particles than a large one, so dots stay apart', () => {
  const small = particleBudget('balanced', 'shapeshifter', 32);
  const large = particleBudget('balanced', 'shapeshifter', 110);
  assert.ok(small < large / 2, `${small} vs ${large}`);
  assert.ok(small >= 64 && small <= 260, String(small));
  assert.strictEqual(particleBudget('balanced', 'shapeshifter', 0), 800);   // size unknown: the mode decides
});

test('Minimal dot stays sparse', () => {
  assert.ok(particleBudget('balanced', 'dot', 110) < particleBudget('balanced', 'shapeshifter', 110) / 3);
});

test('every shape stays inside the orb', () => {
  for (const kind of ['sphere', 'cloud', 'helix', 'crystal', 'play', 'mail', 'search', 'check', 'shield']) {
    const { pts } = generate(kind, 500);
    assert.strictEqual(pts.length, 1500);
    for (let i = 0; i < pts.length; i += 3) {
      const r = Math.hypot(pts[i], pts[i + 1], pts[i + 2]);
      assert.ok(Number.isFinite(r) && r < 0.95, `${kind}[${i / 3}] r=${r}`);
    }
  }
});

test('the sphere is a clean shell', () => {
  const { pts } = generate('sphere', 300);
  for (let i = 0; i < pts.length; i += 3) assert.ok(Math.abs(Math.hypot(pts[i], pts[i + 1], pts[i + 2]) - 0.7) < 1e-5);
});

test('shapes are the same every time (no flicker between builds)', () => {
  assert.deepStrictEqual(generate('cloud', 200).pts, generate('cloud', 200).pts);
});

test('the gem is an icosahedron: 12 corners, 30 equal edges', () => {
  assert.strictEqual(GEM.V.length, 12);
  assert.strictEqual(GEM.E.length, 30);
  const len = (e) => Math.hypot(...[0, 1, 2].map((k) => GEM.V[e[0]][k] - GEM.V[e[1]][k]));
  const first = len(GEM.E[0]);
  for (const e of GEM.E) assert.ok(Math.abs(len(e) - first) < 1e-9);
});

test('crystal corners are marked to glow', () => {
  const { hi } = generate('crystal', 1000);
  const lit = hi.reduce((a, b) => a + b, 0);
  assert.ok(lit > 50 && lit < 160, String(lit));
});
