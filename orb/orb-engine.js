/*
 * orb-engine.js: reference particle renderer for the assistant's floating orb.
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
 *   orb.destroy();
 */
(function (root) {
  'use strict';

  var STYLES = {
    nebula:       { base: 'cloud',   wander: 0.05,  size: 1.5, tilt: 0.20, density: 1.2 },
    shapeshifter: { base: 'sphere',  wander: 0.012, size: 1.9, tilt: 0.15, density: 1.0 },
    helix:        { base: 'helix',   wander: 0.01,  size: 1.8, tilt: 0.30, density: 0.9 },
    crystal:      { base: 'crystal', wander: 0.006, size: 1.6, tilt: 0.40, density: 1.0 },
    dot:          { base: 'sphere',  wander: 0.004, size: 1.4, tilt: 0.10, density: 0.25 }
  };

  // particles per orb, active fps, idle fps (0 = draw one frame then stop)
  var PERF = {
    eco:      { particles: 300,  fps: 20, idleFps: 0 },
    balanced: { particles: 800,  fps: 30, idleFps: 10 },
    max:      { particles: 1500, fps: 60, idleFps: 30 }
  };

  var STATE_COLOURS = { thinking: '#A47CFF', confirm: '#FFB547', error: '#FF5C5C', done: '#45F29A' };
  var SPIN = { idle: 0.25, listening: 0.6, thinking: 1.4, speaking: 0.5, confirm: 0.15, error: 0.05, done: 0.8 };

  function hexToRgb(h) { var n = parseInt(h.replace('#', ''), 16); return [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }

  function rng(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = a + 0x6D2B79F5 | 0;
      var t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
      return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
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

  // Returns { pts: Float32Array(n*3), hi: Uint8Array(n) } in model space (radius ~0.75, y up).
  function generate(kind, n) {
    var R = rng(kind.length * 977 + 13), pts = new Float32Array(n * 3), hi = new Uint8Array(n), i;
    function put(i, x, y, z) { pts[3 * i] = x; pts[3 * i + 1] = y; pts[3 * i + 2] = z; }
    if (kind === 'sphere') {
      for (i = 0; i < n; i++) { var y = 1 - 2 * (i + 0.5) / n, r = Math.sqrt(1 - y * y), th = i * 2.39996; put(i, Math.cos(th) * r * 0.7, y * 0.7, Math.sin(th) * r * 0.7); }
    } else if (kind === 'cloud') {
      for (i = 0; i < n; i++) { var u = R() * 2 - 1, t2 = R() * Math.PI * 2, r0 = Math.sqrt(1 - u * u), rad = 0.78 * Math.pow(R(), 0.55); put(i, Math.cos(t2) * r0 * rad, u * rad, Math.sin(t2) * r0 * rad); }
    } else if (kind === 'helix') {
      for (i = 0; i < n; i++) {
        if (R() < 0.8) { var tt = R() * 2 - 1, ang = tt * Math.PI * 3.2 + (i % 2) * Math.PI; put(i, Math.cos(ang) * 0.36 + (R() - 0.5) * 0.03, tt * 0.8, Math.sin(ang) * 0.36 + (R() - 0.5) * 0.03); }
        else { var tr = Math.floor(R() * 22) / 21 * 2 - 1, an = tr * Math.PI * 3.2, f = R() * 2 - 1; put(i, Math.cos(an) * 0.36 * f, tr * 0.8, Math.sin(an) * 0.36 * f); }
      }
    } else if (kind === 'crystal') {
      var p = (1 + Math.sqrt(5)) / 2, sc = 0.74 / Math.sqrt(1 + p * p);
      var V = [[-1, p, 0], [1, p, 0], [-1, -p, 0], [1, -p, 0], [0, -1, p], [0, 1, p], [0, -1, -p], [0, 1, -p], [p, 0, -1], [p, 0, 1], [-p, 0, -1], [-p, 0, 1]], E = [];
      for (var a = 0; a < 12; a++) for (var b = a + 1; b < 12; b++) {
        var d = Math.pow(V[a][0] - V[b][0], 2) + Math.pow(V[a][1] - V[b][1], 2) + Math.pow(V[a][2] - V[b][2], 2);
        if (Math.abs(d - 4) < 0.01) E.push([a, b]);
      }
      for (i = 0; i < n; i++) {
        if (R() < 0.14) { var v = V[Math.floor(R() * 12)]; hi[i] = 1; put(i, v[0] * sc + (R() - 0.5) * 0.05, v[1] * sc + (R() - 0.5) * 0.05, v[2] * sc + (R() - 0.5) * 0.05); }
        else {
          var e = E[Math.floor(R() * E.length)], A = V[e[0]], B = V[e[1]], g = R(), j = 0.012;
          put(i, (A[0] + (B[0] - A[0]) * g) * sc + (R() - 0.5) * j, (A[1] + (B[1] - A[1]) * g) * sc + (R() - 0.5) * j, (A[2] + (B[2] - A[2]) * g) * sc + (R() - 0.5) * j);
        }
      }
    } else {
      var lines = iconLines(kind) || iconLines('check'), segs = [], total = 0;
      lines.forEach(function (pl) {
        for (var k = 0; k < pl.length - 1; k++) { var s0 = pl[k], s1 = pl[k + 1], L = Math.hypot(s1[0] - s0[0], s1[1] - s0[1]); segs.push([s0, s1, total, L]); total += L; }
      });
      for (i = 0; i < n; i++) {
        var dd = R() * total, s = segs[segs.length - 1];
        for (var q = 0; q < segs.length; q++) { if (dd < segs[q][2] + segs[q][3]) { s = segs[q]; break; } }
        var fr = (dd - s[2]) / s[3];
        put(i, (s[0][0] + (s[1][0] - s[0][0]) * fr) * 0.85 + (R() - 0.5) * 0.03, (s[0][1] + (s[1][1] - s[0][1]) * fr) * 0.85 + (R() - 0.5) * 0.03, (R() - 0.5) * 0.14);
      }
    }
    return { pts: pts, hi: hi };
  }

  function OrbRenderer(canvas, opts) {
    opts = opts || {};
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.background = opts.background || null;          // null = transparent (for a floating overlay)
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
    this._onVis = this._onVisibility.bind(this);
    this._tick = this._tick.bind(this);
    this._build();
  }

  OrbRenderer.prototype._build = function () {
    var st = STYLES[this._style] || STYLES.nebula, pf = PERF[this._perf] || PERF.balanced;
    var n = Math.max(80, Math.round(pf.particles * st.density));
    this.n = n; this.cfg = st;
    var g = generate(this._targetKind(), n), R = rng(this._style.length * 31 + 7);
    this.tg = g.pts; this.hi = g.hi;
    this.p = new Float32Array(n * 3); this.v = new Float32Array(n * 3); this.seed = new Float32Array(n);
    for (var i = 0; i < n; i++) { this.seed[i] = R(); for (var k = 0; k < 3; k++) this.p[3 * i + k] = (R() - 0.5) * 2.4; }
    this.yaw = R() * 6; this._fresh = true;
  };

  OrbRenderer.prototype._targetKind = function () {
    if (this.shapeShift && this.shape !== 'orb') return this.shape;
    return (STYLES[this._style] || STYLES.nebula).base;
  };

  OrbRenderer.prototype.setState = function (s) { this.state = s; this._wake(); };
  OrbRenderer.prototype.setShape = function (s) {
    if (s === this.shape) return; this.shape = s;
    var g = generate(this._targetKind(), this.n); this.tg = g.pts; this.hi = g.hi; this._wake();
  };
  OrbRenderer.prototype.setStyle = function (s) { if (s !== this._style) { this._style = s; this._build(); this._wake(); } };
  OrbRenderer.prototype.setPerformance = function (m) { if (m !== this._perf) { this._perf = m; this._build(); this._wake(); } };
  OrbRenderer.prototype.setAccent = function (hex) { this.accent = hex; this._wake(); };
  OrbRenderer.prototype.setLevel = function (x) { this.level = x; };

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
    var idle = this.state === 'idle';
    var fps = this.reducedMotion ? Math.min(pf.fps, 10) : (idle ? pf.idleFps : pf.fps);
    if (fps === 0) { this._draw(now / 1000, 0.016); return; } // single frame, then sleep until _wake()
    var interval = 1000 / fps;
    if (now - this._last >= interval - 1) { this._last = now; this._draw(now / 1000, Math.min(0.05, (now - (this._lt || now)) / 1000)); this._lt = now; }
    this._raf = requestAnimationFrame(this._tick);
  };

  OrbRenderer.prototype._draw = function (t, dt) {
    var c = this.canvas, ctx = this.ctx, mode = this.state;
    var dpr = (typeof devicePixelRatio === 'number' ? devicePixelRatio : 1);
    var w = c.clientWidth || c.width, h = c.clientHeight || c.height;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); this._fresh = true; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    var target = hexToRgb(this.stateColours[mode] || this.accent);
    var blend = Math.min(1, dt * 4 || 1);
    for (var k = 0; k < 3; k++) this._col[k] += (target[k] - this._col[k]) * blend;
    var r = this._col[0] | 0, g = this._col[1] | 0, b = this._col[2] | 0;

    var motion = this.reducedMotion ? 0.3 : 1;
    var sway = this.shapeShift && this.shape !== 'orb';
    if (sway) { var d = 0.45 * Math.sin(t * 0.9) - this.yaw; d = Math.atan2(Math.sin(d), Math.cos(d)); this.yaw += d * Math.min(1, dt * 3); }
    else this.yaw += (SPIN[mode] || 0.25) * dt * motion;
    var pitch = this.cfg.tilt + 0.1 * Math.sin(t * 0.5) * motion;
    var cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);

    var lvl = this.level;
    var la = lvl != null ? 0.03 + 0.14 * lvl : 0.05 + 0.1 * Math.abs(Math.sin(t * 6.1) * Math.sin(t * 2.7 + 1));
    var sa = lvl != null ? 0.3 + 0.7 * lvl : 0.65 + 0.35 * Math.sin(t * 2.1);

    // clear (transparent overlay) or fade (trails on a solid background)
    ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
    if (!this.background) ctx.clearRect(0, 0, w, h);
    else { ctx.fillStyle = this._fresh ? this.background : this._fade(this.background); ctx.fillRect(0, 0, w, h); }
    this._fresh = false;
    ctx.globalCompositeOperation = 'lighter';

    var R = Math.min(w, h) * 0.5, cx = w / 2, cyy = h / 2;
    var gr = ctx.createRadialGradient(cx, cyy, 0, cx, cyy, R * 0.75);
    gr.addColorStop(0, 'rgba(' + r + ',' + g + ',' + b + ',' + (this.background ? 0.07 : 0.18) + ')');
    gr.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = gr; ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = 'rgb(' + r + ',' + g + ',' + b + ')';

    var tg = this.tg, p = this.p, v = this.v, wa = this.cfg.wander * motion, sz0 = this.cfg.size * Math.max(1, R / 142);
    for (var i = 0; i < this.n; i++) {
      var sd = this.seed[i], j = 3 * i;
      var x = tg[j] + Math.sin(t * 0.9 + sd * 12.1) * wa, y = tg[j + 1] + Math.cos(t * 0.7 + sd * 7.3) * wa, z = tg[j + 2] + Math.sin(t * 0.8 + sd * 3.7) * wa;
      var s = 1;
      if (mode === 'idle') s = 1 + 0.035 * Math.sin(t * 1.4) * motion;
      else if (mode === 'listening') s = 0.86 + la;
      else if (mode === 'thinking' && sway) s = 0.95 + 0.05 * Math.sin(t * 5 - y * 4) * motion; // keep icons readable
      else if (mode === 'thinking') { var rr = Math.hypot(x, z), a = t * 1.6 * motion * (1.25 - Math.min(1, rr / 0.75)), ca = Math.cos(a), sn = Math.sin(a), nx = x * ca - z * sn; z = x * sn + z * ca; x = nx; s = 0.95; }
      else if (mode === 'speaking') s = 1 + 0.13 * Math.sin(y * 7 - t * 9) * sa * motion;
      else if (mode === 'confirm') s = 1 + 0.05 * Math.sin(t * 3.2) * motion;
      else if (mode === 'error') { s = 0.9; x += (Math.random() - 0.5) * 0.05 * motion; y += (Math.random() - 0.5) * 0.05 * motion; }
      else if (mode === 'done') s = 1.1;
      x *= s; y *= s; z *= s;
      v[j] = v[j] * 0.84 + (x - p[j]) * 0.07; v[j + 1] = v[j + 1] * 0.84 + (y - p[j + 1]) * 0.07; v[j + 2] = v[j + 2] * 0.84 + (z - p[j + 2]) * 0.07;
      p[j] += v[j]; p[j + 1] += v[j + 1]; p[j + 2] += v[j + 2];
      var x1 = p[j] * cy + p[j + 2] * sy, z1 = -p[j] * sy + p[j + 2] * cy;
      var y1 = p[j + 1] * cp - z1 * sp, z2 = p[j + 1] * sp + z1 * cp;
      var f = 2.4 / (2.4 + z2), nf = Math.max(0.1, Math.min(1, 0.5 - z2 * 0.6));
      var size = sz0 * (0.6 + 0.8 * nf) * f * (this.hi[i] ? 1.8 : 1);
      ctx.globalAlpha = 0.15 + 0.85 * nf;
      ctx.fillRect(cx + x1 * f * R - size / 2, cyy - y1 * f * R - size / 2, size, size);
    }
    ctx.globalAlpha = 1;
  };

  OrbRenderer.prototype._fade = function (bg) {
    var c = hexToRgb(bg); return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',0.34)';
  };

  OrbRenderer.STYLES = Object.keys(STYLES);
  OrbRenderer.STATES = Object.keys(SPIN);
  OrbRenderer.SHAPES = ['orb', 'play', 'mail', 'search', 'check', 'shield'];
  OrbRenderer.PERFORMANCE = Object.keys(PERF);

  if (typeof module !== 'undefined' && module.exports) module.exports = OrbRenderer;
  root.OrbRenderer = OrbRenderer;
})(typeof globalThis !== 'undefined' ? globalThis : this);
