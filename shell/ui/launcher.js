/*
 * The typing popup. Opens with the typing shortcut, the tray icon or the orb's menu; shows the
 * reply underneath; keeps focus for a follow-up; closes with Esc, or by itself once you've moved on.
 */
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke;
  var listen = T.event.listen;

  var $ = function (id) { return document.getElementById(id); };
  var input = $('input'), bar = $('bar'), results = $('results'), mic = $('mic'), mark = $('mark');

  var settings = { orb: {}, message_box: { auto_hide_s: 6, theme: 'system' }, performance: { mode: 'balanced' } };
  var state = OverlayState.create();
  var renderer = null;
  var FULL_FPS = { eco: 20, balanced: 30, max: 60 };
  var shown = false;
  var hovering = false;
  var history = [], histIndex = 0;
  var lastView = null;
  var timer = 0;
  var shownAt = 0;

  function send(msg) {
    return invoke('core_send', { msg: msg }).catch(function (err) { apply({ ev: 'notice', text: String(err) }); });
  }
  function hide(restore) { return invoke('launcher_hide', { restore: !!restore }); }

  // ------------------------------------------------------------------ settings
  function applySettings(s) {
    settings = {
      orb: s.orb || settings.orb,
      message_box: s.message_box || settings.message_box,
      performance: s.performance || settings.performance
    };
    var o = settings.orb;
    document.body.dataset.theme = settings.message_box.theme || 'system';
    document.documentElement.style.setProperty('--accent', o.resting_colour || '#38E1FF');
    if (!renderer) {
      renderer = new OrbRenderer($('orb-canvas'), {
        style: o.style || 'nebula', accent: o.resting_colour || '#38E1FF', stateColours: o.state_colours || {},
        performance: settings.performance.mode || 'balanced', shapeShift: o.shape_shift !== false, background: null,
        backdrop: true, scale: 0.78,
        // the popup is only open while you use it, so it animates at the mode's full rate even when idle
        idleFps: FULL_FPS[settings.performance.mode] || 30,
        reducedMotion: o.animation && o.animation !== 'full' ? true : undefined
      });
      if (shown) renderer.start();
      updateRegion();                                 // the hit area follows the orb's drawn size
    } else {
      renderer.setStyle(o.style || 'nebula');
      renderer.setAccent(o.resting_colour || '#38E1FF');
      renderer.stateColours = Object.assign({}, renderer.stateColours, o.state_colours || {});
      renderer.setPerformance(settings.performance.mode || 'balanced');
      renderer.idleFps = FULL_FPS[settings.performance.mode] || 30;
      renderer.shapeShift = o.shape_shift !== false;
    }
    render(true);
  }

  // ------------------------------------------------------------------ click-through region
  var queued = false;
  function updateRegion() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () {
      queued = false;
      var shapes = [];
      var m = mark.getBoundingClientRect(), b = bar.getBoundingClientRect();
      // exactly the orb's bead, so no transparent corner of the mark is ever part of the window
      var rr = renderer ? renderer.drawnRadius() + 1 : m.width / 2, mx = m.left + m.width / 2, my = m.top + m.height / 2;
      shapes.push({ x: mx - rr, y: my - rr, w: 2 * rr, h: 2 * rr, ellipse: true });
      shapes.push({ x: b.left, y: b.top, w: b.width, h: b.height, radius: 16 });
      if (!results.hidden) {
        var r = results.getBoundingClientRect();
        shapes.push({ x: r.left, y: r.top, w: r.width, h: r.height, radius: 14 });
      }
      invoke('set_hit_region', { shapes: shapes }).catch(function () {});
    });
  }
  if (window.ResizeObserver) new ResizeObserver(updateRegion).observe(results);

  // ------------------------------------------------------------------ rendering
  function apply(ev) {
    state = OverlayState.reduce(state, ev, Date.now());
    render(false);
  }

  function render(force) {
    var focused = document.hasFocus();
    var v = OverlayState.view(state, Date.now(), {
      autoHideMs: (settings.message_box.auto_hide_s || 6) * 1000, hovering: hovering
    });
    if (renderer && (!lastView || lastView.orb !== v.orb)) {
      renderer.setState(v.orb);
      if (v.orb !== 'listening' && v.orb !== 'speaking') renderer.setLevel(null);
    }
    if (renderer && (!lastView || lastView.shape !== v.shape)) renderer.setShape(v.shape);
    mic.classList.toggle('live', v.orb === 'listening');
    mic.setAttribute('aria-label', v.orb === 'listening' ? 'Stop listening' : 'Talk instead');

    var hasResults = v.lines.length > 0 || !!v.status;
    if (force || !lastView || lastView.lines !== v.lines || lastView.status !== v.status) {
      results.textContent = '';
      v.lines.forEach(function (l) {
        var p = document.createElement('p');
        p.className = l.kind + (l.tone ? ' ' + l.tone : '');
        p.textContent = l.text;
        results.appendChild(p);
      });
      if (v.status) {
        var st = document.createElement('p'); st.className = 'status'; st.textContent = v.status;
        results.appendChild(st);
      }
    }
    // replies from this popup stay while you're in it; older ones follow the usual auto-hide
    var showResults = hasResults && (v.open || (focused && state.changedAt >= shownAt));
    if (results.hidden === showResults) { results.hidden = !showResults; updateRegion(); }
    lastView = v;

    // once you've moved on to another app and the reply has had its time, close quietly
    if (shown && !focused && !v.open && !hovering) { hide(false); return; }
    clearTimeout(timer);
    if (shown) timer = setTimeout(function () { render(false); }, 300);
  }

  // ------------------------------------------------------------------ input
  bar.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    history.push(text); histIndex = history.length;
    input.value = '';
    if (renderer) renderer.pulse(0.6, 0.8);           // the swarm takes the command in
    send({ cmd: 'text', text: text });
  });

  // a small ripple through the orb as you type
  input.addEventListener('input', function () { if (renderer) renderer.pulse(0.12); });

  input.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { e.preventDefault(); hide(true); }
    else if (e.key === 'ArrowUp' && history.length) {
      e.preventDefault(); histIndex = Math.max(0, histIndex - 1); input.value = history[histIndex];
    } else if (e.key === 'ArrowDown' && history.length) {
      e.preventDefault(); histIndex = Math.min(history.length, histIndex + 1); input.value = history[histIndex] || '';
    }
  });

  mic.addEventListener('click', function () { send({ cmd: 'talk' }); input.focus(); });

  window.addEventListener('blur', function () {
    // clicked away with nothing to show: close straight away
    setTimeout(function () {
      if (shown && !document.hasFocus() && !input.value && !lastView.lines.length && !state.busy &&
          state.voice !== 'listening') hide(false);
      else render(false);
    }, 150);
  });
  window.addEventListener('focus', function () { render(false); });
  document.addEventListener('mouseenter', function () { hovering = true; });
  document.addEventListener('mouseleave', function () { hovering = false; });
  document.addEventListener('contextmenu', function (e) { if (e.target !== input) e.preventDefault(); });

  // ------------------------------------------------------------------ events
  listen('core', function (e) {
    var ev = e.payload || {};
    switch (ev.ev) {
      case 'level': if (renderer && shown) renderer.setLevel(ev.v); return;
      case 'apps': return;
      case 'type': invoke('launcher_toggle'); return;
      case 'settings': applySettings(ev.settings || {}); return;
      case 'ready': applySettings(ev.settings || {}); apply(ev); return;
      default: apply(ev);
    }
  }).then(function () { invoke('core_send', { msg: { cmd: 'sync' } }).catch(function () {}); });   // as in app.js: "ready" comes anyway

  listen('shell', function (e) {
    var ev = e.payload || {};
    if (ev.ev !== 'launcher') return;
    shown = ev.open;
    if (shown) {
      shownAt = Date.now();
      if (renderer) renderer.start();
      input.focus();
      input.select();
      updateRegion();
      render(true);
    } else {
      if (renderer) renderer.stop();
      clearTimeout(timer);
    }
  });

  updateRegion();
})();
