/*
 * orb-engine.js: particle renderer for the assistant's floating orb (v2).
 * No dependencies. Plain 2D canvas (no GPU required).
 *
 * Usage:
 *   const orb = new OrbRenderer(canvasElement, { style: 'nebula', accent: '#38E1FF', performance: 'balanced' });
 *   orb.start();
 *   orb.setState('listening');   // idle | listening | thinking | speaking | confirm | error | done
 *   orb.setShape('mail');        // orb | play | mail | search | check | shield  (shape-shift)
 *   orb.setStyle('crystal');     // nebula | shapeshifter | helix | crystal | dot
 *   orb.setAccent('#9B7BFF');    // resting colour
 *   orb.setPerformance('eco');   // eco | balanced | max
 *   orb.setLevel(0.0–1.0);       // optional: live mic/TTS loudness drives listening/speaking motion
 *   orb.pulse(0.5);              // optional: a ripple through the swarm (negative pulls it in)
 *   orb.setZoom(1.14);           // optional: grow or shrink smoothly, drawn sharp (no CSS scaling)
 *   orb.destroy();
 *
 * Options beyond the four above:
 *   background: null             // null = transparent (for a floating overlay), or a CSS colour
 *   backdrop:   false            // soft dark disc behind the orb so it reads on any wallpaper
 *   scale:      1                // orb radius as a fraction of half the canvas (leave room for glow)
 *   idleFps:    undefined        // override the performance mode's idle frame rate
 *
 * How it stays sharp at small sizes: particles are drawn as round sprites (a hot core and a soft
 * halo), and the particle count follows the orb's size on screen, so dots never merge into a blob.
 * A cheap bloom pass (one tiny blurred copy) and motion trails give the glow.
 */
(function (root) {
  'use strict';

  // base shape, drift, dot size, camera tilt, particle density, glow, sparkle
  var STYLES = {
    nebula:       { base: 'cloud',   wander: 0.045, dot: 1.0,  tilt: 0.20, density: 1.2,  glow: 1.0,  twinkle: 0.45 },
    shapeshifter: { base: 'sphere',  wander: 0.010, dot: 1.10, tilt: 0.15, density: 1.0,  glow: 0.9,  twinkle: 0.20 },
    helix:        { base: 'helix',   wander: 0.008, dot: 1.05, tilt: 0.30, density: 0.9,  glow: 1.0,  twinkle: 0.30 },
    crystal:      { base: 'crystal', wander: 0.004, dot: 1.00, tilt: 0.40, density: 1.0,  glow: 1.1,  twinkle: 0.20 },
    dot:          { base: 'sphere',  wander: 0.004, dot: 1.20, tilt: 0.10, density: 0.25, glow: 0.8,  twinkle: 0.15 }
  };

  // particle ceiling, active fps, idle fps (0 = settle, draw one frame, then stop), motion trails
  var PERF = {
    eco:      { particles: 300,  fps: 20, idleFps: 0,  trails: false },
    balanced: { particles: 800,  fps: 30, idleFps: 10, trails: true },
    max:      { particles: 1500, fps: 60, idleFps: 30, trails: true }
  };

  var STATE_COLOURS = { thinking: '#A47CFF', confirm: '#FFB547', error: '#E0393B', done: '#45F29A' };
  var SPIN = { idle: 0.25, listening: 0.6, thinking: 1.4, speaking: 0.5, confirm: 0.15, error: 0.05, done: 0.8 };
  // share of the previous frame kept per 1/30 s (motion trails)
  var TRAIL = { idle: 0.42, listening: 0.4, thinking: 0.7, speaking: 0.5, confirm: 0.35, error: 0.15, done: 0.55 };

  var BEAD = 0.96;           // backdrop bead radius as a share of the orb's radius
  var CORE = 0.2;          // the bright core's share of a sprite's width
  var SETTLED = 0.0004;    // mean particle speed below which the swarm counts as still

  function hexToRgb(h) { var n = parseInt(String(h).replace('#', ''), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  function rgba(r, g, b, a) { return 'rgba(' + (r | 0) + ',' + (g | 0) + ',' + (b | 0) + ',' + a + ')'; }
  function mix(a, b, f) { return a + (b - a) * f; }

  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = a + 0x6D2B79F5 | 0;
      var t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
  }

  function makeCanvas(w, h) {
    if (typeof document !== 'undefined') { var c = document.createElement('canvas'); c.width = w; c.height = h; return c; }
    if (typeof OffscreenCanvas !== 'undefined') return new OffscreenCanvas(w, h);
    return null;
  }

  function iconLines(kind) {
    var circ = [];
    for (var i = 0; i <= 40; i++) { var a = i / 40 * Math.PI * 2; circ.push([-0.12 + Math.cos(a) * 0.36, 0.12 + Math.sin(a) * 0.36]); }
    return {
      play:   [[[-0.32, 0.5], [0.52, 0], [-0.32, -0.5], [-0.32, 0.5]]],
      mail:   [[[-0.62, 0.42], [0.62, 0.42], [0.62, -0.42], [-0.62, -0.42], [-0.62, 0.42]], [[-0.62, 0.42], [0, -0.06], [0.62, 0.42]]],
      search: [circ, [[0.14, -0.14], [0.56, -0.56]]],
      check:  [[[-0.55, 0.02], [-0.16, -0.38], [0.58, 0.42]]],
      shield: [[[0, 0.62], [0.5, 0.44], [0.46, -0.08], [0, -0.62], [-0.46, -0.08], [-0.5, 0.44], [0, 0.62]], [[-0.2, 0.02], [-0.04, -0.16], [0.24, 0.2]]]
    }[kind];
  }

  // The 20-sided gem: 12 corners and 30 edges, scaled to the orb's radius.
  var GEM = (function () {
    var p = (1 + Math.sqrt(5)) / 2, sc = 0.74 / Math.sqrt(1 + p * p);
    var V = [[-1, p, 0], [1, p, 0], [-1, -p, 0], [1, -p, 0], [0, -1, p], [0, 1, p], [0, -1, -p], [0, 1, -p], [p, 0, -1], [p, 0, 1], [-p, 0, -1], [-p, 0, 1]], E = [];
    for (var a = 0; a < 12; a++) for (var b = a + 1; b < 12; b++) {
      var d = Math.pow(V[a][0] - V[b][0], 2) + Math.pow(V[a][1] - V[b][1], 2) + Math.pow(V[a][2] - V[b][2], 2);
      if (Math.abs(d - 4) < 0.01) E.push([a, b]);
    }
    return { V: V.map(function (v) { return [v[0] * sc, v[1] * sc, v[2] * sc]; }), E: E };
  })();

  // Returns { pts: Float32Array(n*3), hi: Uint8Array(n) } in model space (radius ~0.75, y up).
  function generate(kind, n) {
    var R = rng(kind.length * 977 + 13), pts = new Float32Array(n * 3), hi = new Uint8Array(n), i;
    function put(i, x, y, z) { pts[3 * i] = x; pts[3 * i + 1] = y; pts[3 * i + 2] = z; }
    if (kind === 'sphere') {
      for (i = 0; i < n; i++) { var y = 1 - 2 * (i + 0.5) / n, r = Math.sqrt(1 - y * y), th = i * 2.39996; put(i, Math.cos(th) * r * 0.7, y * 0.7, Math.sin(th) * r * 0.7); }
    } else if (kind === 'cloud') {
      for (i = 0; i < n; i++) {
        var u = R() * 2 - 1, t2 = R() * Math.PI * 2, r0 = Math.sqrt(1 - u * u), rad = 0.78 * Math.pow(R(), 0.62);
        put(i, Math.cos(t2) * r0 * rad, u * rad, Math.sin(t2) * r0 * rad);
        if (rad < 0.2 && R() < 0.35) hi[i] = 1;            // a few bright stars near the heart
      }
    } else if (kind === 'helix') {
      for (i = 0; i < n; i++) {
        if (R() < 0.8) { var tt = R() * 2 - 1, ang = tt * Math.PI * 3.2 + (i % 2) * Math.PI; put(i, Math.cos(ang) * 0.36 + (R() - 0.5) * 0.03, tt * 0.8, Math.sin(ang) * 0.36 + (R() - 0.5) * 0.03); }
        else { var tr = Math.floor(R() * 22) / 21 * 2 - 1, an = tr * Math.PI * 3.2, f = R() * 2 - 1; put(i, Math.cos(an) * 0.36 * f, tr * 0.8, Math.sin(an) * 0.36 * f); }
      }
    } else if (kind === 'crystal') {
      var V = GEM.V, E = GEM.E;
      for (i = 0; i < n; i++) {
        if (R() < 0.1) { var v = V[Math.floor(R() * 12)]; hi[i] = 1; put(i, v[0] + (R() - 0.5) * 0.04, v[1] + (R() - 0.5) * 0.04, v[2] + (R() - 0.5) * 0.04); }
        else {
          var e = E[Math.floor(R() * E.length)], A = V[e[0]], B = V[e[1]], g = R(), j = 0.008;
          put(i, A[0] + (B[0] - A[0]) * g + (R() - 0.5) * j, A[1] + (B[1] - A[1]) * g + (R() - 0.5) * j, A[2] + (B[2] - A[2]) * g + (R() - 0.5) * j);
        }
      }
    } else {
      var lines = iconLines(kind) || iconLines('check'), segs = [], total = 0;
      lines.forEach(function (pl) {
        for (var k = 0; k < pl.length - 1; k++) { var s0 = pl[k], s1 = pl[k + 1], L = Math.hypot(s1[0] - s0[0], s1[1] - s0[1]); segs.push([s0, s1, total, L]); total += L; }
      });
      for (i = 0; i < n; i++) {
        var dd = (i + R() * 0.6) / n * total, s = segs[segs.length - 1];   // evenly along the strokes
        for (var q = 0; q < segs.length; q++) { if (dd < segs[q][2] + segs[q][3]) { s = segs[q]; break; } }
        var fr = (dd - s[2]) / s[3];
        put(i, (s[0][0] + (s[1][0] - s[0][0]) * fr) * 0.85 + (R() - 0.5) * 0.025, (s[0][1] + (s[1][1] - s[0][1]) * fr) * 0.85 + (R() - 0.5) * 0.025, (R() - 0.5) * 0.1);
      }
    }
    return { pts: pts, hi: hi };
  }

  // How many particles to draw. The mode sets a ceiling; the orb's size on screen sets how many fit
  // before neighbouring dots touch (fewer, crisper dots on a small orb).
  function particleBudget(perf, style, radiusDevicePx) {
    var pf = PERF[perf] || PERF.balanced, st = STYLES[style] || STYLES.nebula;
    var want = pf.particles * st.density;
    if (radiusDevicePx > 0) want = Math.min(want, 1500 * Math.pow(radiusDevicePx / 130, 1.7) * st.density);
    return Math.max(st.density < 0.5 ? 36 : 64, Math.round(want));
  }

  // Round particle sprite: white-hot centre, coloured core, soft halo. Cached per (rounded) colour.
  var sprites = {}, spriteOrder = [];
  function sprite(r, g, b, hot) {
    var key = (r >> 2) + ',' + (g >> 2) + ',' + (b >> 2) + (hot ? 'h' : '');
    var s = sprites[key];
    if (s) return s;
    var S = 64, h = S / 2;
    s = makeCanvas(S, S);
    if (!s) return null;
    var x = s.getContext('2d'), gr = x.createRadialGradient(h, h, 0, h, h, h);
    var w1 = hot ? 0.85 : 0.5, w2 = hot ? 0.45 : 0.18;
    gr.addColorStop(0,    rgba(mix(r, 255, w1), mix(g, 255, w1), mix(b, 255, w1), 1));
    gr.addColorStop(0.06, rgba(mix(r, 255, w2), mix(g, 255, w2), mix(b, 255, w2), 1));
    gr.addColorStop(0.13, rgba(r, g, b, 0.92));
    gr.addColorStop(0.19, rgba(r, g, b, 0.3));
    gr.addColorStop(0.32, rgba(r, g, b, 0.07));
    gr.addColorStop(0.55, rgba(r, g, b, 0.015));
    gr.addColorStop(1,    rgba(r, g, b, 0));
    x.fillStyle = gr; x.fillRect(0, 0, S, S);
    sprites[key] = s; spriteOrder.push(key);
    if (spriteOrder.length > 64) delete sprites[spriteOrder.shift()];
    return s;
  }

  function OrbRenderer(canvas, opts) {
    opts = opts || {};
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.background = opts.background || null;          // null = transparent (for a floating overlay)
    this.backdrop = !!opts.backdrop;
    this.scale = opts.scale > 0 ? opts.scale : 1;
    this.idleFps = opts.idleFps;
    this.stateColours = Object.assign({}, STATE_COLOURS, opts.stateColours || {});
    this.accent = opts.accent || '#38E1FF';
    this.state = 'idle';
    this.shape = 'orb';
    this.shapeShift = opts.shapeShift !== false;
    this.level = null;                                   // live audio level 0..1, or null to simulate
    this.reducedMotion = opts.reducedMotion != null ? opts.reducedMotion
      : (typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches);
    this._style = opts.style || 'nebula';
    this._perf = opts.performance || 'balanced';
    this._running = false; this._raf = 0; this._last = 0; this._lt = 0;
    this._col = hexToRgb(this.accent);
    this._zoom = 1; this._zoomTo = 1;
    this._gem = 0;                                        // crystal edges fade in/out with the shape
    this._energy = 1;
    this._onVis = this._onVisibility.bind(this);
    this._tick = this._tick.bind(this);
    this._xf = [0, 0, 0];
    this.n = 0;
    this.cfg = STYLES[this._style] || STYLES.nebula;
    this._resize(particleBudget(this._perf, this._style, this._radiusDevice()), true);
  }

  OrbRenderer.prototype._radiusDevice = function () {
    var c = this.canvas, dpr = (typeof devicePixelRatio === 'number' ? devicePixelRatio : 1);
    var w = c.clientWidth || c.width, h = c.clientHeight || c.height;
    return Math.min(w, h) * 0.5 * this.scale * dpr;
  };

  // (Re)allocate for n particles, keeping the ones already in flight.
  OrbRenderer.prototype._resize = function (n, first) {
    var R = rng(this._style.length * 31 + 7 + n), old = this.n;
    var p = new Float32Array(n * 3), v = new Float32Array(n * 3), seed = new Float32Array(n), k = new Float32Array(n);
    for (var i = 0; i < n; i++) {
      seed[i] = R(); k[i] = 0.05 + 0.06 * R();             // uneven springs: shapes flow, not snap
      if (i < old) { for (var a = 0; a < 3; a++) { p[3 * i + a] = this.p[3 * i + a]; v[3 * i + a] = this.v[3 * i + a]; } }
      else {
        var spread = first ? 1.7 : 0.15;                  // first build swarms in from outside
        for (var b = 0; b < 3; b++) p[3 * i + b] = (R() - 0.5) * spread;
      }
    }
    this.n = n; this.p = p; this.v = v; this.seed = seed; this.k = k;
    if (first) this.yaw = R() * 6;
    this._retarget();
    this._energy = 1;
  };

  OrbRenderer.prototype._targetKind = function () {
    if (this.shapeShift && this.shape !== 'orb') return this.shape;
    return this.cfg.base;
  };

  OrbRenderer.prototype._retarget = function () {
    var g = generate(this._targetKind(), this.n); this.tg = g.pts; this.hi = g.hi;
  };

  // Push the swarm outward (+) or inward (−), with a little swirl, then let the springs bring it home.
  OrbRenderer.prototype.pulse = function (strength, swirl) {
    if (this.reducedMotion) strength *= 0.3;
    var p = this.p, v = this.v, s = strength * 0.035, sw = (swirl || 0) * 0.03;
    for (var i = 0; i < this.n; i++) {
      var j = 3 * i, x = p[j], y = p[j + 1], z = p[j + 2], d = Math.hypot(x, y, z) || 1, m = s * (0.6 + 0.8 * this.seed[i]);
      v[j] += x / d * m - z * sw; v[j + 1] += y / d * m; v[j + 2] += z / d * m + x * sw;
    }
    this._energy = 1; this._wake();
  };

  OrbRenderer.prototype.setState = function (s) {
    if (s === this.state) return;
    this.state = s;
    if (s === 'listening') this.pulse(-0.5);
    else if (s === 'done') this.pulse(0.9);
    else if (s === 'thinking') this.pulse(0.15, 0.8);
    else if (s === 'error') this.pulse(0.4);
    this._energy = 1; this._wake();
  };
  OrbRenderer.prototype.setShape = function (s) {
    if (s === this.shape) return;
    var before = this._targetKind(); this.shape = s;
    if (this._targetKind() !== before) { this._retarget(); this.pulse(0.7, 1.2); }
    this._wake();
  };
  OrbRenderer.prototype.setStyle = function (s) {
    if (s === this._style || !STYLES[s]) return;
    this._style = s; this.cfg = STYLES[s];
    this._resize(particleBudget(this._perf, s, this._radiusDevice()));
    this.pulse(0.6, 1.0);
  };
  OrbRenderer.prototype.setPerformance = function (m) {
    if (m === this._perf || !PERF[m]) return;
    this._perf = m; this._resize(particleBudget(m, this._style, this._radiusDevice())); this._wake();
  };
  OrbRenderer.prototype.setAccent = function (hex) { this.accent = hex; this._energy = 1; this._wake(); };
  OrbRenderer.prototype.setLevel = function (x) { this.level = x; };
  OrbRenderer.prototype.setZoom = function (z) { this._zoomTo = z; this._energy = 1; this._wake(); };
  // Radius, in CSS px, of what the orb draws (its backdrop bead, or the particles), at the target zoom.
  // A window can use it as its exact hit area: nothing transparent is left around the orb.
  OrbRenderer.prototype.drawnRadius = function () {
    var c = this.canvas, w = c.clientWidth || c.width, h = c.clientHeight || c.height;
    var R = Math.min(w, h) * 0.5 * this.scale * this._zoomTo;
    return Math.min(Math.min(w, h) / 2 - 1, R * BEAD);
  };

  OrbRenderer.prototype.start = function () {
    if (this._running) return; this._running = true;
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', this._onVis);
    this._raf = requestAnimationFrame(this._tick);
  };
  OrbRenderer.prototype.stop = function () { this._running = false; cancelAnimationFrame(this._raf); this._raf = 0; };
  OrbRenderer.prototype.destroy = function () {
    this.stop();
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', this._onVis);
  };
  OrbRenderer.prototype._onVisibility = function () {
    if (document.hidden) { cancelAnimationFrame(this._raf); this._raf = 0; } else this._wake();
  };
  OrbRenderer.prototype._wake = function () {
    if (this._running && !this._raf && !(typeof document !== 'undefined' && document.hidden)) this._raf = requestAnimationFrame(this._tick);
  };

  OrbRenderer.prototype._tick = function (now) {
    this._raf = 0;
    if (!this._running) return;
    var pf = PERF[this._perf] || PERF.balanced;
    var idleFps = this.idleFps != null ? this.idleFps : pf.idleFps;
    var fps = this.state === 'idle' ? idleFps : pf.fps;
    if (this.reducedMotion) fps = Math.min(fps, 10);
    if (fps === 0) {
      // still mode: finish any movement (a morph, a pulse, a colour fade) smoothly, then draw one sharp frame and sleep
      if (this._energy < SETTLED) { this._draw(now / 1000, 0); return; }
      fps = pf.fps;
    }
    var interval = 1000 / fps;
    if (now - this._last >= interval - 1) {
      this._last = now;
      this._draw(now / 1000, Math.min(0.1, (now - (this._lt || now)) / 1000) || 1 / fps);
      this._lt = now;
    }
    this._raf = requestAnimationFrame(this._tick);
  };

  // The state's effect on one particle's resting place (model space). Writes into this._xf.
  OrbRenderer.prototype._shape = function (x, y, z, t, sway, motion, la, sa) {
    var s = 1, mode = this.state;
    if (mode === 'idle') s = 1 + 0.035 * Math.sin(t * 1.4) * motion;
    else if (mode === 'listening') s = 0.86 + la;
    else if (mode === 'thinking' && sway) s = 0.95 + 0.05 * Math.sin(t * 5 - y * 4) * motion; // keep icons readable
    else if (mode === 'thinking') {
      var rr = Math.hypot(x, z), a = t * 1.6 * motion * (1.25 - Math.min(1, rr / 0.75)), ca = Math.cos(a), sn = Math.sin(a), nx = x * ca - z * sn;
      z = x * sn + z * ca; x = nx; s = 0.95;
    }
    else if (mode === 'speaking') s = 1 + 0.13 * Math.sin(y * 7 - t * 9) * sa * motion;
    else if (mode === 'confirm') s = 1 + 0.05 * Math.sin(t * 3.2) * motion;
    else if (mode === 'error') { s = 0.9; x += (Math.random() - 0.5) * 0.04 * motion; y += (Math.random() - 0.5) * 0.04 * motion; }
    else if (mode === 'done') s = 1.1;
    this._xf[0] = x * s; this._xf[1] = y * s; this._xf[2] = z * s;
  };

  OrbRenderer.prototype._layers = function (W, H) {
    if (!this._L || this._L.width !== W || this._L.height !== H) {
      this._L = makeCanvas(W, H);
      this._B = makeCanvas(Math.max(1, Math.ceil(W / 3)), Math.max(1, Math.ceil(H / 3)));
    }
  };

  OrbRenderer.prototype._draw = function (t, dt) {
    var c = this.canvas, ctx = this.ctx, mode = this.state, cfg = this.cfg;
    var pf = PERF[this._perf] || PERF.balanced;
    var dpr = (typeof devicePixelRatio === 'number' ? devicePixelRatio : 1);
    var w = c.clientWidth || c.width / dpr, h = c.clientHeight || c.height / dpr;
    var W = Math.max(1, Math.round(w * dpr)), H = Math.max(1, Math.round(h * dpr));
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    this._layers(W, H);
    var L = this._L, lc = L.getContext('2d');

    // match the particle count to the orb's size on screen
    var Rd0 = Math.min(W, H) * 0.5 * this.scale;
    var want = particleBudget(this._perf, this._style, Rd0);
    if (Math.abs(want - this.n) > this.n * 0.12) this._resize(want);

    var still = dt === 0, motion = this.reducedMotion ? 0.3 : 1;
    var ease = still ? 1 : Math.min(1, dt * 4);
    var target = hexToRgb(this.stateColours[mode] || this.accent), colourGap = 0;
    for (var k = 0; k < 3; k++) { var dc = target[k] - this._col[k]; colourGap += Math.abs(dc); this._col[k] += dc * ease; }
    var r = this._col[0] | 0, g = this._col[1] | 0, b = this._col[2] | 0;
    this._zoom += (this._zoomTo - this._zoom) * (still ? 1 : Math.min(1, dt * 10));

    var sway = this.shapeShift && this.shape !== 'orb';
    if (!still) {
      if (sway) { var d = 0.45 * Math.sin(t * 0.9) - this.yaw; d = Math.atan2(Math.sin(d), Math.cos(d)); this.yaw += d * Math.min(1, dt * 3); }
      else this.yaw += (SPIN[mode] || 0.25) * dt * motion;
    }
    var pitch = cfg.tilt + 0.1 * Math.sin(t * 0.5) * motion;
    var cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);

    var lvl = this.level;
    var la = lvl != null ? 0.03 + 0.14 * lvl : 0.05 + 0.1 * Math.abs(Math.sin(t * 6.1) * Math.sin(t * 2.7 + 1));
    var sa = lvl != null ? 0.3 + 0.7 * lvl : 0.65 + 0.35 * Math.sin(t * 2.1);

    // particle layer: fade the last frame for trails, or start clean
    var keep = (pf.trails && !this.reducedMotion && !still) ? Math.pow(TRAIL[mode] || 0.4, dt * 30) : 0;
    lc.setTransform(1, 0, 0, 1, 0, 0);
    lc.globalAlpha = 1;
    if (keep > 0.03) { lc.globalCompositeOperation = 'destination-out'; lc.fillStyle = 'rgba(0,0,0,' + (1 - keep).toFixed(3) + ')'; lc.fillRect(0, 0, W, H); }
    else lc.clearRect(0, 0, W, H);
    lc.globalCompositeOperation = 'lighter';

    var R = Rd0 * this._zoom, cx = W / 2, cyy = H / 2;
    var core = Math.max(1.5, Math.min(2.8, 1.4 + R / 110)) * cfg.dot;   // core diameter, device px
    var normal = sprite(r, g, b, false), hot = sprite(r, g, b, true);

    // crystal: faint edges and glowing corners under the particles
    var gemTarget = (this._targetKind() === 'crystal') ? 1 : 0;
    this._gem += (gemTarget - this._gem) * (still ? 1 : Math.min(1, dt * 3));

    var tg = this.tg, p = this.p, v = this.v, kk = this.k, wa = cfg.wander * motion, tw = cfg.twinkle * motion;
    var steps = still ? 0 : Math.max(1, Math.min(6, Math.round(dt * 60)));
    var energy = 0, xf = this._xf;
    for (var i = 0; i < this.n; i++) {
      var sd = this.seed[i], j = 3 * i;
      this._shape(tg[j] + Math.sin(t * 0.9 + sd * 12.1) * wa, tg[j + 1] + Math.cos(t * 0.7 + sd * 7.3) * wa, tg[j + 2] + Math.sin(t * 0.8 + sd * 3.7) * wa,
                  t, sway, motion, la, sa);
      var ki = kk[i];
      for (var st = 0; st < steps; st++) {
        v[j] = v[j] * 0.84 + (xf[0] - p[j]) * ki; v[j + 1] = v[j + 1] * 0.84 + (xf[1] - p[j + 1]) * ki; v[j + 2] = v[j + 2] * 0.84 + (xf[2] - p[j + 2]) * ki;
        p[j] += v[j]; p[j + 1] += v[j + 1]; p[j + 2] += v[j + 2];
      }
      energy += Math.abs(v[j]) + Math.abs(v[j + 1]) + Math.abs(v[j + 2]);
      var x1 = p[j] * cy + p[j + 2] * sy, z1 = -p[j] * sy + p[j + 2] * cy;
      var y1 = p[j + 1] * cp - z1 * sp, z2 = p[j + 1] * sp + z1 * cp;
      var f = 2.4 / (2.4 + z2), nf = Math.max(0.08, Math.min(1, 0.5 - z2 * 0.6));
      var spark = tw ? 1 - tw + tw * Math.pow(0.5 + 0.5 * Math.sin(t * (1.3 + sd * 2.6) + sd * 40), 3) * 1.6 : 1;
      var big = this.hi[i] ? 1.6 : 1;
      var D = core * (0.55 + 0.6 * nf) * f * big / CORE;
      lc.globalAlpha = Math.min(1, (0.14 + 0.86 * nf * Math.sqrt(nf)) * spark);
      var spr = (nf > 0.7 || this.hi[i]) ? hot : normal;
      if (spr) lc.drawImage(spr, cx + x1 * f * R - D / 2, cyy - y1 * f * R - D / 2, D, D);
    }
    this._energy = still ? 0 : energy / this.n + colourGap / 255 * 0.01 + Math.abs(this._zoomTo - this._zoom) * 0.01;

    // compose: backdrop, halo, bloom, particles
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
    if (this.background) { ctx.fillStyle = this.background; ctx.fillRect(0, 0, W, H); }
    else ctx.clearRect(0, 0, W, H);
    var edge = Math.min(W, H) / 2, sil = R * 0.8;
    if (this.backdrop) {
      // a dark glass bead: solid enough to read on a white page, with a soft edge and a faint rim
      var br = Math.min(edge - 1, R * BEAD);
      var bd = ctx.createRadialGradient(cx, cyy - br * 0.25, 0, cx, cyy, br);
      bd.addColorStop(0, 'rgba(16,22,34,0.97)'); bd.addColorStop(0.85, 'rgba(7,10,17,0.96)');
      bd.addColorStop(0.95, 'rgba(7,10,17,0.9)'); bd.addColorStop(1, 'rgba(7,10,17,0)');
      ctx.fillStyle = bd; ctx.fillRect(0, 0, W, H);
      ctx.lineWidth = Math.max(1, br / 40);
      ctx.strokeStyle = rgba(r, g, b, 0.22);
      ctx.beginPath(); ctx.arc(cx, cyy, br * 0.93, 0, Math.PI * 2); ctx.stroke();
    }
    var halo = ctx.createRadialGradient(cx, cyy, 0, cx, cyy, Math.min(edge, sil * 1.35));
    var hs = cfg.glow * (this.background ? 0.6 : 1);
    halo.addColorStop(0, rgba(r, g, b, 0.2 * hs)); halo.addColorStop(0.45, rgba(r, g, b, 0.09 * hs));
    halo.addColorStop(0.8, rgba(r, g, b, 0.025 * hs)); halo.addColorStop(1, rgba(r, g, b, 0));
    ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = halo; ctx.fillRect(0, 0, W, H);

    var B = this._B;
    if (B) {
      var bc = B.getContext('2d');
      bc.setTransform(1, 0, 0, 1, 0, 0); bc.globalCompositeOperation = 'source-over'; bc.globalAlpha = 1;
      bc.clearRect(0, 0, B.width, B.height);
      if ('filter' in bc) bc.filter = 'blur(' + Math.max(1, R / 60).toFixed(1) + 'px)';
      bc.drawImage(L, 0, 0, B.width, B.height);
      if ('filter' in bc) bc.filter = 'none';
      ctx.globalAlpha = 0.5 * cfg.glow;
      ctx.drawImage(B, 0, 0, W, H);
    }
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = this.background || this.backdrop ? 'lighter' : 'source-over';
    ctx.drawImage(L, 0, 0);
    // crystal edges and corners go on top, outside the trails, so they stay sharp
    if (this._gem > 0.02) { ctx.globalCompositeOperation = 'lighter'; this._drawGem(ctx, t, cx, cyy, R, core, hot, motion, la, sa, cy, sy, cp, sp, r, g, b); }
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
  };

  OrbRenderer.prototype._drawGem = function (lc, t, cx, cyy, R, core, hot, motion, la, sa, cy, sy, cp, sp, r, g, b) {
    var V = GEM.V, E = GEM.E, P = [], i;
    for (i = 0; i < V.length; i++) {
      this._shape(V[i][0], V[i][1], V[i][2], t, false, motion, la, sa);
      var x = this._xf[0], y = this._xf[1], z = this._xf[2];
      var x1 = x * cy + z * sy, z1 = -x * sy + z * cy, y1 = y * cp - z1 * sp, z2 = y * sp + z1 * cp;
      var f = 2.4 / (2.4 + z2);
      P.push([cx + x1 * f * R, cyy - y1 * f * R, Math.max(0.08, Math.min(1, 0.5 - z2 * 0.6)), f]);
    }
    lc.lineCap = 'round';
    lc.lineWidth = Math.max(0.8, core * 0.45);
    for (i = 0; i < E.length; i++) {
      var A = P[E[i][0]], Bp = P[E[i][1]], nf = (A[2] + Bp[2]) / 2;
      lc.globalAlpha = this._gem * (0.05 + 0.3 * nf * nf);
      lc.strokeStyle = rgba(r, g, b, 1);
      lc.beginPath(); lc.moveTo(A[0], A[1]); lc.lineTo(Bp[0], Bp[1]); lc.stroke();
    }
    if (!hot) return;
    for (i = 0; i < P.length; i++) {
      var q = P[i], flick = 0.85 + 0.15 * Math.sin(t * 3 + i * 1.7) * motion;
      var D = core * 2.6 * (0.6 + 0.6 * q[2]) * q[3] / CORE;
      lc.globalAlpha = this._gem * (0.15 + 0.6 * q[2] * q[2]) * flick;
      lc.drawImage(hot, q[0] - D / 2, q[1] - D / 2, D, D);
    }
  };

  OrbRenderer.STYLES = Object.keys(STYLES);
  OrbRenderer.STATES = Object.keys(SPIN);
  OrbRenderer.SHAPES = ['orb', 'play', 'mail', 'search', 'check', 'shield'];
  OrbRenderer.PERFORMANCE = Object.keys(PERF);
  OrbRenderer._internals = { generate: generate, particleBudget: particleBudget, iconLines: iconLines, GEM: GEM, PERF: PERF, STYLES: STYLES };

  if (typeof module !== 'undefined' && module.exports) module.exports = OrbRenderer;
  root.OrbRenderer = OrbRenderer;
})(typeof globalThis !== 'undefined' ? globalThis : this);
