/*
 * Overlay page: draws the orb (orb-engine.js, as-is) and the message box, relays clicks and typing
 * to the core, and tells the shell which parts of the window take clicks.
 */
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke;
  var listen = T.event.listen;
  var appWindow = T.window.getCurrentWindow();

  var WIN_HEIGHT = 420;          // CSS px; tall enough for a few lines of reply or the menu
  var GAP = 10;

  var DEFAULTS = {
    orb: { style: 'nebula', resting_colour: '#38E1FF', state_colours: {}, size_px: 64, position: 'bottom-right',
           free_position: null, opacity: 0.95, animation: 'full', shape_shift: true },
    message_box: { style: 'glass', font: 'Inter', font_size: 14, radius: 14, max_width: 380, auto_hide_s: 6, theme: 'system' },
    performance: { mode: 'balanced' },
    voice: { reply: 'voice' },
    assistant: { push_to_talk: 'Ctrl+Space', type_hotkey: 'Alt+Shift+Space' }
  };

  var $ = function (id) { return document.getElementById(id); };
  var orbEl = $('orb'), box = $('box'), lines = $('lines'), menu = $('menu'), closeBtn = $('close');

  var settings = DEFAULTS;
  var state = OverlayState.create();
  var renderer = null;
  var hovering = false;
  var visible = true;
  var launcherOpen = false;           // while the typing popup is open, replies show there instead
  var lastView = null;
  var timer = 0;
  var staticStop = 0;

  // ------------------------------------------------------------------ helpers
  function merge(base, over) {
    var out = {};
    Object.keys(base).forEach(function (k) {
      var b = base[k], o = over && over[k];
      out[k] = (b && typeof b === 'object' && !Array.isArray(b)) ? merge(b, o || {}) : (o === undefined || o === null ? b : o);
    });
    if (over) Object.keys(over).forEach(function (k) { if (!(k in out)) out[k] = over[k]; });
    return out;
  }

  function send(msg) {
    return invoke('core_send', { msg: msg }).catch(function (err) {
      apply({ ev: 'notice', text: String(err) });
    });
  }

  function slotSize() { return Math.round(settings.orb.size_px * 1.32); }

  // ------------------------------------------------------------------ settings & layout
  function applySettings(next) {
    var prevOrb = settings.orb, first = !renderer;
    settings = merge(DEFAULTS, next);
    var o = settings.orb, mb = settings.message_box, root = document.documentElement.style;
    root.setProperty('--orb', o.size_px + 'px');
    root.setProperty('--slot', slotSize() + 'px');
    root.setProperty('--gap', GAP + 'px');
    root.setProperty('--radius', mb.radius + 'px');
    root.setProperty('--font-size', mb.font_size + 'px');
    root.setProperty('--max-width', mb.max_width + 'px');
    root.setProperty('--accent', o.resting_colour);
    root.setProperty('--font', '"' + mb.font + '", "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif');
    document.body.dataset.theme = mb.theme;
    document.body.dataset.style = mb.style;
    document.body.dataset.anchor = mb.anchor || 'beside-orb';
    $('orb-canvas').style.opacity = o.opacity;
    $('menu-speak').setAttribute('aria-checked', String(settings.voice.reply !== 'text'));
    $('kbd-talk').textContent = settings.assistant.push_to_talk || '';
    $('kbd-type').textContent = settings.assistant.type_hotkey || '';

    if (first) {
      renderer = new OrbRenderer($('orb-canvas'), {
        style: o.style, accent: o.resting_colour, stateColours: o.state_colours,
        performance: settings.performance.mode, shapeShift: o.shape_shift, background: null,
        backdrop: true, scale: o.size_px / slotSize(),
        reducedMotion: o.animation !== 'full' ? true : undefined
      });
      renderer.start();
    } else {
      renderer.setStyle(o.style);
      renderer.setAccent(o.resting_colour);
      renderer.stateColours = Object.assign({}, renderer.stateColours, o.state_colours || {});
      renderer.setPerformance(settings.performance.mode);
      renderer.shapeShift = o.shape_shift;
      renderer.scale = o.size_px / slotSize();
    }
    if (o.animation !== 'full') renderer.reducedMotion = true;
    else renderer.reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    var moved = first || !prevOrb || prevOrb.position !== o.position || prevOrb.size_px !== o.size_px ||
      prevOrb.follow_cursor_monitor !== o.follow_cursor_monitor ||
      String(prevOrb.free_position) !== String(o.free_position);
    if (moved) place();
    render(true);
  }

  function place() {
    var o = settings.orb;
    var free = o.position === 'free' && Array.isArray(o.free_position) ? o.free_position : null;
    return invoke('place', {
      position: free ? 'free' : o.position, free: free, slot: slotSize(),
      width: settings.message_box.max_width + GAP + slotSize(), height: WIN_HEIGHT,
      follow: !!o.follow_cursor_monitor
    }).then(function (corner) {
      document.body.dataset.corner = corner;
      updateRegion();
    }).catch(function (err) { console.error('place failed', err); });
  }

  // ------------------------------------------------------------------ click-through region
  var regionQueued = false;
  function updateRegion() {
    if (regionQueued) return;
    regionQueued = true;
    requestAnimationFrame(function () {
      regionQueued = false;
      var shapes = [];
      // always the grown size, so the orb is never clipped while it grows
      var r = orbEl.getBoundingClientRect(), d = settings.orb.size_px * 1.14 + 8;
      shapes.push({ x: r.left + r.width / 2 - d / 2, y: r.top + r.height / 2 - d / 2, w: d, h: d, ellipse: true });
      if (box.classList.contains('shown')) {
        var b = box.getBoundingClientRect();
        shapes.push({ x: b.left, y: b.top, w: b.width, h: b.height, radius: settings.message_box.radius });
      }
      if (!menu.hidden) {
        var m = menu.getBoundingClientRect();
        shapes.push({ x: m.left, y: m.top, w: m.width, h: m.height, radius: 12 });
      }
      invoke('set_hit_region', { shapes: shapes }).catch(function () {});
    });
  }
  if (window.ResizeObserver) {
    var ro = new ResizeObserver(updateRegion);
    ro.observe(box); ro.observe(menu);
  }
  window.addEventListener('resize', updateRegion);

  // ------------------------------------------------------------------ rendering
  function apply(ev) {
    state = OverlayState.reduce(state, ev, Date.now());
    render(false);
  }

  function render(force) {
    var v = OverlayState.view(state, Date.now(), {
      autoHideMs: (settings.message_box.auto_hide_s || 0) * 1000, hovering: hovering || !menu.hidden
    });
    if (renderer) {
      if (!lastView || lastView.orb !== v.orb) {
        renderer.setState(v.orb);
        if (v.orb !== 'listening' && v.orb !== 'speaking') renderer.setLevel(null);
        if (settings.orb.animation === 'static') animateBriefly();
      }
      if (!lastView || lastView.shape !== v.shape) renderer.setShape(v.shape);
    }
    orbEl.classList.toggle('grown', v.grown);
    if (renderer) renderer.setZoom(v.grown ? 1.14 : 1);

    if (force || !lastView || lastView.lines !== v.lines || lastView.status !== v.status) drawLines(v.lines, v.status);
    setBoxOpen(v.open && !launcherOpen);
    orbEl.setAttribute('aria-label', 'Assistant, ' + v.orb + '. Click to talk, drag to move, right-click for options.');
    lastView = v;

    clearTimeout(timer);
    if (v.animating) timer = setTimeout(function () { render(false); }, 250);
  }

  function drawLines(list, status) {
    lines.textContent = '';
    list.forEach(function (l) {
      var p = document.createElement('p');
      p.className = l.kind + (l.tone ? ' ' + l.tone : '');
      p.textContent = l.text;
      lines.appendChild(p);
    });
    if (status) {
      var st = document.createElement('p');
      st.className = 'status';
      st.textContent = status;
      lines.appendChild(st);
    }
    updateRegion();
  }

  var closeTimer = 0;
  function setBoxOpen(open) {
    var isOpen = box.classList.contains('shown');
    if (open === isOpen) return;
    clearTimeout(closeTimer);
    if (open) {
      box.hidden = false;
      requestAnimationFrame(function () { box.classList.add('shown'); updateRegion(); });
    } else {
      box.classList.remove('shown');
      closeTimer = setTimeout(function () { box.hidden = true; updateRegion(); }, 170);
    }
  }

  // "Static" animation: draw the change, then stop (SPEC Part E, screen 5)
  function animateBriefly() {
    clearTimeout(staticStop);
    if (!visible) return;
    renderer.start();
    staticStop = setTimeout(function () { renderer.stop(); }, 700);
  }

  function openLauncher() {
    menu.hidden = true;
    updateRegion();
    invoke('launcher_show').catch(function () {});
  }

  // ------------------------------------------------------------------ orb: click to talk, drag to move
  var press = null;
  orbEl.addEventListener('mousedown', function (e) {
    if (e.button !== 0) return;
    press = { x: e.screenX, y: e.screenY, dragging: false };
  });
  window.addEventListener('mousemove', function (e) {
    if (!press || press.dragging || !(e.buttons & 1)) return;
    if (Math.abs(e.screenX - press.x) + Math.abs(e.screenY - press.y) > 6) {
      press.dragging = true;
      menu.hidden = true;
      appWindow.startDragging().catch(function () {});
    }
  });
  window.addEventListener('mouseup', function (e) {
    if (!press) return;
    var wasDrag = press.dragging;
    press = null;
    if (wasDrag || e.button !== 0 || !orbEl.contains(e.target)) return;
    if (!menu.hidden) { menu.hidden = true; updateRegion(); return; }
    send({ cmd: 'talk' });
  });
  orbEl.addEventListener('contextmenu', function (e) {
    e.preventDefault();
    menu.hidden = !menu.hidden;
    updateRegion();
    render(false);
  });
  document.addEventListener('contextmenu', function (e) { e.preventDefault(); });

  // ------------------------------------------------------------------ menu & box
  var menuTimer = 0;
  menu.addEventListener('mouseleave', function () {
    menuTimer = setTimeout(function () { menu.hidden = true; updateRegion(); render(false); }, 1200);
  });
  menu.addEventListener('mouseenter', function () { clearTimeout(menuTimer); });

  menu.addEventListener('click', function (e) {
    var btn = e.target.closest('button');
    if (!btn) return;
    var act = btn.dataset.act;
    menu.hidden = true;
    updateRegion();
    if (act === 'type') openLauncher();
    else if (act === 'talk') send({ cmd: 'talk' });
    else if (act === 'undo') send({ cmd: 'undo' });
    else if (act === 'speak') send({ cmd: 'set', changes: { 'voice.reply': settings.voice.reply === 'text' ? 'voice' : 'text' } });
    else if (act === 'corner') send({ cmd: 'set', changes: { 'orb.position': 'bottom-right' } });
    else if (act === 'settings') invoke('settings_open', { wizard: false });
    else if (act === 'hide') invoke('set_hidden', { hidden: true });
    else if (act === 'quit') invoke('quit');
    render(false);
  });

  box.addEventListener('mouseenter', function () { hovering = true; });
  box.addEventListener('mouseleave', function () { hovering = false; render(false); });
  closeBtn.addEventListener('click', function () {
    apply({ ev: 'dismiss' });
    send({ cmd: 'stop_speaking' });
  });

  // ------------------------------------------------------------------ events
  listen('core', function (e) {
    var ev = e.payload || {};
    switch (ev.ev) {
      case 'level': if (renderer) renderer.setLevel(ev.v); return;   // ~30/s: straight to the orb
      case 'apps': return;
      case 'type': return;                                            // the popup handles it
      case 'settings': applySettings(ev.settings || {}); return;
      case 'open_settings':                                           // "open the voice settings"
        if (ev.section) localStorage.setItem('settings_goto', ev.section);
        invoke('settings_open', { wizard: false });
        return;
      case 'ready':
        applySettings(ev.settings || {});
        apply(ev);
        if (!localStorage.getItem('welcomed')) {
          localStorage.setItem('welcomed', '1');
          apply({ ev: 'hint', text: 'Hi. Press ' + (ev.talk_hotkey || 'the orb') + ' and talk, or ' +
            (ev.type_hotkey || 'right-click me') + ' to type. You can drag me anywhere.' });
        }
        return;
      default: apply(ev);
    }
  }).then(function () {
    // the core may have started before this page. If it hasn't yet, its "ready" will come anyway,
    // so a failed sync says nothing (no "restarting" notice on a normal start).
    invoke('core_send', { msg: { cmd: 'sync' } }).catch(function () {});
  });

  listen('shell', function (e) {
    var ev = e.payload || {};
    if (ev.ev === 'menu') {
      if (ev.id === 'type') openLauncher();
      else if (ev.id === 'talk') send({ cmd: 'talk' });
    } else if (ev.ev === 'notice') {
      apply(ev);
    } else if (ev.ev === 'launcher') {
      launcherOpen = ev.open;
      render(false);
    } else if (ev.ev === 'dragged') {
      send({ cmd: 'set', changes: { 'orb.position': 'free', 'orb.free_position': [ev.x, ev.y] } });
    } else if (ev.ev === 'displays_changed') {
      place();
    } else if (ev.ev === 'visible') {
      visible = ev.visible;
      if (!renderer) return;
      if (!visible) renderer.stop();
      else if (settings.orb.animation !== 'static') renderer.start();
      else animateBriefly();
    }
  });

  // first paint with defaults so the orb shows up at once; the core's settings follow
  applySettings({});
})();
