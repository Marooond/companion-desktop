// Settings window and first-run wizard (SPEC Part E). The same screens serve both: in the wizard
// they come one at a time with Back / Skip / Continue; in Settings they're sections in a sidebar.
// Every change is checked by the core and saved at once (no Save button), except the personal
// details vault, which saves when you press Save.
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke, listen = T.event.listen;
  var M = window.SettingsModel;
  var $ = function (id) { return document.getElementById(id); };

  var WIZARD = new URLSearchParams(location.search).get('wizard') === '1';
  var snap = null;               // { settings, defaults, editable, locked, meta }
  var current = null;            // section id
  var step = 0;                  // wizard position
  var cleanups = [];             // stop previews, meters, listeners when leaving a section
  var lastOwnSave = 0;

  // ------------------------------------------------------------------ talking to the core
  var nextId = 1, pending = {}, handlers = {};

  function rpc(method, params) {
    var id = 'w' + Date.now().toString(36) + (nextId++);
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      invoke('core_send', { msg: { cmd: 'rpc', id: id, method: method, params: params || {} } }).catch(function (err) {
        delete pending[id];
        reject({ message: String(err) });
      });
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject({ message: "The assistant didn't answer. Is it still running?" }); }
      }, method === 'accents_install' ? 4 * 3600000 : method === 'voice_preview' ? 180000 : method === 'wake_listen' ? 60000 : 15000);
    });
  }

  function on(ev, fn) { handlers[ev] = fn; }

  listen('core', function (e) {
    var ev = e.payload || {};
    if (ev.ev === 'reply' && pending[ev.id]) {
      var p = pending[ev.id]; delete pending[ev.id];
      if (ev.ok) p.resolve(ev.result); else p.reject(ev.error || { message: 'Something went wrong.' });
      return;
    }
    if (ev.ev === 'settings' && snap && Date.now() - lastOwnSave > 1500) refreshFromCore();
    if (ev.ev === 'core_down' || ev.ev === 'core_failed') toast(ev.text || 'The assistant stopped.', true);
    if (ev.ev === 'open_settings' && snap && !WIZARD) { var s = takeGoto(); if (s) render(s); }
    if (handlers[ev.ev]) handlers[ev.ev](ev);
  });

  // the assistant asked for a section ("open the voice settings"): the orb window leaves its id here
  function takeGoto() {
    var id = localStorage.getItem('settings_goto');
    localStorage.removeItem('settings_goto');
    return M.settingsSections().some(function (s) { return s.id === id; }) ? id : null;
  }

  function refreshFromCore() {
    rpc('snapshot').then(function (s) {
      snap = s;
      var busy = document.activeElement && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
      if (!busy && !recording) render(current, true);
    }).catch(function () {});
  }

  // ------------------------------------------------------------------ settings values
  function val(key) { return M.get(snap.settings, key); }
  function def(key) { return M.get(snap.defaults, key); }

  function save(changes, quiet) {
    lastOwnSave = Date.now();
    return rpc('set', { changes: changes }).then(function (r) {
      snap.settings = r.settings;
      if (!quiet) toast('Saved');
      return r;
    }).catch(function (err) {
      toast(err.message || "Couldn't save that.", true);
      render(current, true);              // put the control back to what's really saved
      throw err;
    });
  }

  // ------------------------------------------------------------------ small DOM kit
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v == null || v === false) return;
      if (k === 'text') el.textContent = v;
      else if (k === 'html') el.innerHTML = v;
      else if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    });
    for (var i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }
  function append(el, c) {
    if (c == null || c === false) return;
    if (Array.isArray(c)) c.forEach(function (x) { append(el, x); });
    else el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }

  var ICON = {
    welcome: '<path d="M12 21s-7-4.5-7-10a7 7 0 0 1 14 0c0 5.5-7 10-7 10z"/><circle cx="12" cy="11" r="2.5"/>',
    assistant: '<path d="M12 3a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3z"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
    mic: '<path d="M4 9v6M8 6v12M12 3v18M16 7v10M20 10v4"/>',
    voice: '<path d="M4 10v4h4l5 4V6L8 10H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12"/>',
    orb: '<circle cx="12" cy="12" r="8"/><circle cx="9" cy="10" r="1"/><circle cx="14" cy="9" r="1"/><circle cx="13" cy="14" r="1"/><circle cx="9" cy="14.5" r=".6"/>',
    box: '<rect x="3" y="5" width="18" height="12" rx="3"/><path d="M7 21l3-4"/>',
    personality: '<circle cx="12" cy="12" r="9"/><path d="M8.5 14.5a4.5 4.5 0 0 0 7 0M9 9.5h.01M15 9.5h.01"/>',
    brain: '<path d="M12 4v16M8 6a3 3 0 0 0-3 3 3 3 0 0 0 0 6 3 3 0 0 0 3 3M16 6a3 3 0 0 1 3 3 3 3 0 0 1 0 6 3 3 0 0 1-3 3"/>',
    monitors: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M9 20h6M12 16v4"/>',
    safety: '<path d="M12 3l7 3v5c0 4.5-3 8.5-7 10-4-1.5-7-5.5-7-10V6l7-3z"/><path d="M9 12l2 2 4-4"/>',
    vault: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    apps: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
    research: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
    performance: '<path d="M13 3L5 14h6l-1 7 8-11h-6l1-7z"/>',
    done: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    play: '<path d="M8 5v14l11-7z"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>'
  };
  function icon(name, cls) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true');
    if (cls) s.setAttribute('class', cls);
    s.innerHTML = ICON[name] || '';
    return s;
  }

  var toastTimer = 0;
  function toast(text, bad) {
    var t = $('toast');
    t.textContent = text; t.classList.toggle('bad', !!bad); t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove('show'); }, bad ? 4500 : 1400);
  }

  function card(title) {
    var c = h('section', { class: 'card' }, title ? h('h2', { text: title }) : null);
    for (var i = 1; i < arguments.length; i++) append(c, arguments[i]);
    return c;
  }
  function row(label, hint, ctl, cls) {
    var ctlBox = h('div', { class: 'ctl' }, ctl);
    // screen readers hear the row's label ("Speak replies, switch"), not the setting's key
    ctlBox.querySelectorAll('[data-autolabel]').forEach(function (el) {
      el.setAttribute('aria-label', el.getAttribute('data-autolabel') === 'shortcut' ? 'Change ' + label + ' shortcut' : label);
    });
    return h('div', { class: 'row' + (cls ? ' ' + cls : '') },
      h('div', { class: 'label' }, h('b', { text: label }), hint ? h('span', { text: hint }) : null), ctlBox);
  }
  // fallback name for a control outside a row: "voice.follow_up_s" -> "follow up"
  function keyLabel(key) { return key.split('.').pop().replace(/_s$/, '').replace(/_/g, ' '); }
  function note(text) { return h('p', { class: 'note', html: text }); }
  function lockedNote() {
    return h('div', { class: 'locked-note' }, icon('lock'),
      h('div', { html: '<b>Locked.</b> These can only be changed here, by you. Voice commands and Claude can’t touch them.' }));
  }

  // ------------------------------------------------------------------ bound controls
  function toggle(key, after) {
    var b = h('button', { class: 'switch', role: 'switch', type: 'button', 'aria-checked': String(!!val(key)), 'aria-label': keyLabel(key), 'data-autolabel': '' });
    b.onclick = function () {
      var next = b.getAttribute('aria-checked') !== 'true';
      b.setAttribute('aria-checked', String(next));
      var ch = {}; ch[key] = next;
      save(ch).then(function () { if (after) after(next); });
    };
    return b;
  }

  function seg(key, options, after) {
    var box = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': keyLabel(key), 'data-autolabel': '' });
    options.forEach(function (o) {
      var b = h('button', { type: 'button', role: 'radio', 'aria-checked': String(val(key) === o[0]), text: o[1],
                            title: o[2] || null, disabled: o[3] || null });
      b.onclick = function () {
        if (val(key) === o[0]) return;
        box.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-checked', String(x === b)); });
        var ch = {}; ch[key] = o[0];
        save(ch).then(function () { if (after) after(o[0]); });
      };
      box.appendChild(b);
    });
    return box;
  }

  function select(key, options, after) {
    var s = h('select', { 'aria-label': keyLabel(key), 'data-autolabel': '' });
    options.forEach(function (o) {
      var opt = h('option', { value: o[0] == null ? '' : o[0], text: o[1] });
      if ((val(key) == null ? '' : String(val(key))) === (o[0] == null ? '' : String(o[0]))) opt.selected = true;
      s.appendChild(opt);
    });
    s.onchange = function () {
      var ch = {}; ch[key] = s.value === '' ? null : s.value;
      save(ch).then(function () { if (after) after(ch[key]); });
    };
    return s;
  }

  function slider(key, min, max, stepSize, fmt, opts) {
    opts = opts || {};
    var toUi = opts.toUi || function (v) { return v; }, fromUi = opts.fromUi || function (v) { return v; };
    var input = h('input', { type: 'range', min: min, max: max, step: stepSize, value: toUi(val(key)), 'aria-label': keyLabel(key), 'data-autolabel': '' });
    var out = h('output', { text: fmt(toUi(val(key))) });
    var timer = 0;
    input.oninput = function () {
      out.textContent = fmt(+input.value);
      if (opts.live) opts.live(fromUi(+input.value));
      clearTimeout(timer);
      timer = setTimeout(function () {
        var ch = {}; ch[key] = fromUi(+input.value); save(ch, true).then(function () { toast('Saved'); });
      }, 350);
    };
    return h('div', { class: 'slider' }, input, out);
  }

  function text(key, placeholder, maxLength, cls) {
    var i = h('input', { type: 'text', value: val(key) || '', placeholder: placeholder || '', maxlength: maxLength || 40,
                         spellcheck: 'false', class: cls || null, 'aria-label': keyLabel(key), 'data-autolabel': '' });
    i.onchange = function () { var ch = {}; ch[key] = i.value; save(ch); };
    i.onkeydown = function (e) { if (e.key === 'Enter') i.blur(); };
    return i;
  }

  // ------------------------------------------------------------------ shortcut recorder
  var recording = null;
  function hotkey(key, statusEl) {
    var b = h('button', { class: 'kbd', type: 'button', text: val(key) || 'Not set', 'aria-label': 'Change shortcut', 'data-autolabel': 'shortcut' });
    var held = '';   // modifiers seen with no key yet ("Ctrl+Alt")
    function stop(textNow) {
      recording = null;
      b.classList.remove('recording');
      b.textContent = textNow || val(key) || 'Not set';
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('keyup', onKeyUp, true);
      window.removeEventListener('blur', onBlur);
      rpc('hotkeys_pause', { on: false }).catch(function () {});   // before the check below: requests run in order
    }
    function onBlur() { stop(); statusEl.textContent = ''; }
    // All keys let go with only modifiers seen: Windows gave the key to whoever registered that shortcut.
    function onKeyUp(e) {
      if (!held || e.ctrlKey || e.altKey || e.shiftKey || e.metaKey) return;
      setStatus(statusEl, 'I only saw ' + held + '. If you pressed a key with it, another app has that shortcut: try another.', 'warn');
      held = '';
      b.textContent = 'Press the new shortcut…';
    }
    function onKey(e) {
      e.preventDefault(); e.stopPropagation();
      if (e.key === 'Escape' && !e.ctrlKey && !e.altKey && !e.metaKey) { stop(); statusEl.textContent = ''; return; }
      var r = M.comboFromKey(e);
      if (r.pending) {
        held = [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Win'].filter(Boolean).join('+');
        b.textContent = held + '+…';
        return;
      }
      held = '';
      if (r.error) { setStatus(statusEl, r.error, 'bad'); return; }
      stop(r.combo);
      if (r.combo === val(key)) { setStatus(statusEl, 'No change.', ''); return; }
      var other = key === 'assistant.push_to_talk' ? ['assistant.type_hotkey', 'Type'] : ['assistant.push_to_talk', 'Talk'];
      if (r.combo === val(other[0])) {
        b.textContent = val(key);
        setStatus(statusEl, 'That’s already the ' + other[1] + ' shortcut. Try another.', 'bad');
        return;
      }
      setStatus(statusEl, 'Checking…', '');
      rpc('hotkey_check', { combo: r.combo }).then(function (res) {
        if (!res.ok) { setStatus(statusEl, res.message, 'bad'); b.textContent = val(key); return; }
        var ch = {}; ch[key] = res.combo;
        save(ch, true).then(function () {
          b.textContent = res.combo;
          setStatus(statusEl, 'Saved. Try ' + res.combo + ' now.', 'ok');
        }).catch(function (err) { setStatus(statusEl, err.message, 'bad'); });
      }).catch(function (err) { setStatus(statusEl, err.message, 'bad'); b.textContent = val(key); });
    }
    b.onclick = function () {
      if (recording) return;
      recording = b;
      b.classList.add('recording');
      b.textContent = 'Press the new shortcut…';
      setStatus(statusEl, 'Hold Ctrl, Alt or Win with a key. Esc cancels.', '');
      held = '';
      // let go of our own shortcuts meanwhile, or Windows swallows them (and starts listening)
      rpc('hotkeys_pause', { on: true }).catch(function () {});
      document.addEventListener('keydown', onKey, true);
      document.addEventListener('keyup', onKeyUp, true);
      window.addEventListener('blur', onBlur);
    };
    cleanups.push(function () { if (recording === b) stop(); });
    return b;
  }

  function setStatus(el, textNow, kind) { el.textContent = textNow; el.className = 'status' + (kind ? ' ' + kind : ''); }

  // ------------------------------------------------------------------ live orbs
  function orb(canvas, opts) {
    var r = new OrbRenderer(canvas, Object.assign({ performance: 'balanced', idleFps: 30, background: null }, opts));
    r.start();
    cleanups.push(function () { r.destroy(); });
    return r;
  }

  // ------------------------------------------------------------------ screens
  var SCREENS = {};

  SCREENS.welcome = function (page) {
    var c = h('canvas', { 'aria-hidden': 'true' });
    var accent = val('orb.resting_colour');
    var r = orb(c, { style: val('orb.style'), accent: accent, backdrop: false, scale: 0.8, shapeShift: false });
    setTimeout(function () { r.pulse(0.8, 0.6); }, 400);
    var name = val('assistant.name');
    append(page, h('div', { class: 'hero' }, c,
      h('h1', { text: WIZARD ? (name ? 'Hi, I’m ' + name + '.' : 'Let’s set up your assistant') : 'Welcome & privacy' }),
      h('p', { text: 'A few quick screens, each with a sensible default, so you can skip any of them. Everything here can be changed later in Settings.' })));
    var col = function (title, colour, items) {
      return h('div', { class: 'card' }, h('h3', {}, h('i', { style: 'background:' + colour }), title),
        h('ul', {}, items.map(function (t) { return h('li', { text: t }); })));
    };
    append(page, h('div', { class: 'privacy' },
      col('Stays on this PC', 'var(--ok)', ['Listening and speech recognition', 'The voice that talks back',
        'Everyday commands (apps, windows, volume, media)', 'Your settings and personal details (encrypted)']),
      col('Goes to Claude, if you add a key', 'var(--accent)', ['Requests the built-in commands can’t handle',
        'A short summary of the conversation so far', 'Which form fields you’ve filled in, never their values']),
      col('Never leaves', 'var(--warn)', ['Recordings: audio is never saved', 'Your API key (Windows Credential Manager only)',
        'Passwords and payment details'])));
    append(page, note('Your settings live in <b>' + escapeHtml(snap.meta.data_dir) + '</b>, never in the project folder.'));
  };

  SCREENS.assistant = function (page) {
    var talkStatus = h('span', { class: 'status' }), typeStatus = h('span', { class: 'status' });
    append(page, card('Name',
      row('Assistant’s name', 'What it calls itself. Leave blank for none.', text('assistant.name', 'e.g. Nova', 40))));
    append(page, card('Shortcuts',
      row('Talk', 'Press it, then speak. Press again to cancel.', h('div', { class: 'ctl' }, talkStatus, hotkey('assistant.push_to_talk', talkStatus))),
      row('Type', 'Opens the typing popup on the screen you’re using.', h('div', { class: 'ctl' }, typeStatus, hotkey('assistant.type_hotkey', typeStatus)))));

    if (!snap.meta.voice_available) {
      append(page, card('Wake word', note('Voice isn’t available on this PC, so the wake word is off. The typing shortcut still works.')));
      return;
    }
    var phrases = snap.meta.wake_models.map(function (m) { return [m.id, '“' + m.label + '”']; });
    var testStatus = h('span', { class: 'status' });
    var meter = h('div', { class: 'meter' }, h('i'), h('span', { class: 'gate' }));
    var gateLine = meter.querySelector('.gate'), bar = meter.querySelector('i');
    function placeGate() { gateLine.style.left = ((val('assistant.wake_word.threshold') || 0.5) * 100) + '%'; }
    placeGate();
    on('wake_score', function (ev) { bar.style.width = Math.min(100, ev.score * 100) + '%'; });
    on('wake_peak', function (ev) {
      if (tuning) setStatus(testStatus, 'Heard it ' + ev.count + (ev.count === 1 ? ' time' : ' times') + '…', '');
    });
    var tuning = false;
    var model = function () { return val('assistant.wake_word.model') || 'hey_jarvis'; };
    var label = function () { return (snap.meta.wake_models.find(function (m) { return m.id === model(); }) || {}).label; };

    var test = h('button', { class: 'btn', type: 'button', text: 'Test it' });
    var tune = h('button', { class: 'btn', type: 'button', text: 'Tune to my voice' });
    test.onclick = function () {
      tuning = false; test.disabled = tune.disabled = true;
      setStatus(testStatus, 'Say “' + label() + '”…', '');
      rpc('wake_listen', { model: model(), seconds: 8, tune: false }).then(function (r) {
        setStatus(testStatus, r.heard ? 'Heard it. That would have woken me.' :
          (r.best > 0.1 ? 'Nearly: it scored ' + Math.round(r.best * 100) + '%. Try “Tune to my voice”.' : 'I didn’t hear it. Check the mic on the Mic screen.'),
          r.heard ? 'ok' : 'warn');
      }).catch(function (err) { setStatus(testStatus, err.message, 'bad'); })
        .then(function () { test.disabled = tune.disabled = false; bar.style.width = '0'; });
    };
    tune.onclick = function () {
      tuning = true; test.disabled = tune.disabled = true;
      setStatus(testStatus, 'Say “' + label() + '” five times, with a short pause between…', '');
      rpc('wake_listen', { model: model(), seconds: 16, tune: true }).then(function (r) {
        if (r.suggested == null) { setStatus(testStatus, 'I only heard it ' + r.peaks.filter(function (p) { return p >= 0.1; }).length + ' times. Try again a bit louder or closer.', 'warn'); return; }
        return save({ 'assistant.wake_word.threshold': r.suggested }, true).then(function () {
          placeGate();
          setStatus(testStatus, 'Tuned: it now wakes at ' + Math.round(r.suggested * 100) + '%.', 'ok');
        });
      }).catch(function (err) { setStatus(testStatus, err.message, 'bad'); })
        .then(function () { tuning = false; test.disabled = tune.disabled = false; bar.style.width = '0'; });
    };
    cleanups.push(function () { rpc('wake_stop').catch(function () {}); });

    var detail = h('div', { hidden: !val('assistant.wake_word.enabled') || null },
      row('Phrase', 'Custom names need a specially trained model, so for now pick one of these.',
        select('assistant.wake_word.model', phrases)),
      row('Sensitivity', 'Higher wakes more easily, but may wake by mistake.',
        slider('assistant.wake_word.threshold', 0.05, 0.9, 0.01, function (v) { return Math.round(v * 100) + '%'; },
          { toUi: function (t) { return +(1 - (t || 0.5)).toFixed(2); }, fromUi: function (s) { return +(1 - s).toFixed(2); },
            live: function (t) { gateLine.style.left = t * 100 + '%'; } })),
      h('div', { class: 'row stack' }, meter, h('div', { class: 'ctl' }, test, tune, testStatus)));
    append(page, card('Wake word',
      row('Listen for a wake phrase', 'Only this small model listens while idle. Off: use the shortcut.',
        toggle('assistant.wake_word.enabled', function (onNow) {
          detail.hidden = !onNow;
          if (onNow && !val('assistant.wake_word.model')) save({ 'assistant.wake_word.model': 'hey_jarvis' }, true).then(function () { render(current, true); });
        })),
      detail));
  };

  SCREENS.mic = function (page) {
    var meterOn = false;
    var meter = h('div', { class: 'meter' }, h('i'), h('span', { class: 'gate' }));
    var bar = meter.querySelector('i'), gateLine = meter.querySelector('.gate');
    var legend = h('div', { class: 'meter-legend' }, h('span', { text: 'Quiet' }), h('span', { text: 'The orange line is where speech starts to count' }), h('span', { text: 'Loud' }));
    var micStatus = h('span', { class: 'status' });
    function gateFor(s) { return 0.002 * Math.pow(4, 1 - 2 * s); }
    function placeGate(s) { gateLine.style.left = (M.meterPos(gateFor(s)) * 100) + '%'; }
    placeGate(val('voice.mic_sensitivity') == null ? 0.5 : val('voice.mic_sensitivity'));
    on('mic_level', function (ev) { bar.style.width = (M.meterPos(ev.rms) * 100) + '%'; });

    var testBtn = h('button', { class: 'btn', type: 'button', text: 'Test microphone' });
    function setMeter(onNow) {
      meterOn = onNow;
      testBtn.textContent = onNow ? 'Stop test' : 'Test microphone';
      if (!onNow) { bar.style.width = '0'; return rpc('mic_test', { on: false }).catch(function () {}); }
      setStatus(micStatus, 'Say something…', '');
      return rpc('mic_test', { on: true }).then(function () { setStatus(micStatus, 'Listening to your mic. Speak normally.', 'ok'); })
        .catch(function (err) { meterOn = false; testBtn.textContent = 'Test microphone'; setStatus(micStatus, err.message, 'bad'); });
    }
    testBtn.onclick = function () { setMeter(!meterOn); };
    cleanups.push(function () { if (meterOn) rpc('mic_test', { on: false }).catch(function () {}); });

    var inSel = h('select', { class: 'device', disabled: true, 'aria-label': 'Microphone' }, h('option', { text: 'Loading…' }));
    var outSel = h('select', { class: 'device', disabled: true, 'aria-label': 'Speaker' }, h('option', { text: 'Loading…' }));
    rpc('devices').then(function (d) {
      fill(inSel, 'voice.input_device', d.inputs);
      fill(outSel, 'voice.output_device', d.outputs);
    }).catch(function (err) { setStatus(micStatus, err.message, 'bad'); });
    function fill(sel, key, names) {
      sel.innerHTML = ''; sel.disabled = false;
      var cur = val(key);
      sel.appendChild(h('option', { value: '', text: 'Windows default' }));
      names.forEach(function (n) { sel.appendChild(h('option', { value: n, text: n })); });
      if (cur && names.indexOf(cur) < 0) sel.appendChild(h('option', { value: cur, text: cur + ' (not connected)' }));
      sel.value = cur || '';
      sel.onchange = function () {
        var ch = {}; ch[key] = sel.value || null;
        save(ch).then(function () { if (key === 'voice.input_device' && meterOn) { setMeter(false).then(function () { setMeter(true); }); } });
      };
    }

    var speakStatus = h('span', { class: 'status' });
    var hear = h('button', { class: 'btn', type: 'button', text: 'Play a test' });
    hear.onclick = function () { preview(val('voice.tts_voice'), speakStatus, hear); };

    append(page, card('Microphone',
      row('Microphone', 'The one you talk into.', inSel),
      h('div', { class: 'row stack' }, meter, legend, h('div', { class: 'ctl' }, testBtn, micStatus)),
      row('Sensitivity', 'Lower ignores background noise; higher hears quiet or distant speech.',
        slider('voice.mic_sensitivity', 0, 1, 0.05, function (v) { return Math.round(v * 100) + '%'; }, { live: placeGate }))));
    if (!snap.meta.voice_available) append(page, note('Voice isn’t available on this PC right now, so the test can’t play.'));
    append(page, card('Speaker',
      row('Speaker', 'Where spoken replies play.', outSel),
      row('Check it', 'Plays a short line in the chosen voice.', h('div', { class: 'ctl' }, speakStatus, hear))));
  };

  // play a voice sample with the choices on screen (downloads the voice the first time)
  function preview(voiceId, statusEl, btn) {
    btn.disabled = true;
    var v = snap.meta.voices.find(function (x) { return x.id === voiceId; });
    setStatus(statusEl, v && !v.installed ? 'Downloading the voice (about ' + v.size_mb + ' MB)…'
      : v && v.engine === 'chatterbox' ? 'Getting the voice ready…' : 'Playing…', '');
    return rpc('voice_preview', { voice: voiceId, speed: val('voice.speed') || 1, pitch: val('voice.pitch') || 0,
                                   volume: val('voice.volume') == null ? 1 : val('voice.volume') })
      .then(function () {
        if (v) v.installed = true;
        setStatus(statusEl, '', '');
      }).catch(function (err) { setStatus(statusEl, err.message, 'bad'); })
      .then(function () { btn.disabled = false; });
  }

  // what the Scottish and Irish group says: why it can't be used, an install button, or a remove button
  function accentHint(list) {
    var any = list[0], installed = list.some(function (v) { return v.installed; });
    var wrap = h('div', { class: 'group-hint' });
    if (installed) {
      var rm = h('button', { class: 'btn ghost danger', type: 'button', text: 'Remove (frees about 9 GB)' });
      rm.onclick = function () {
        rm.disabled = true;
        rpc('accents_remove').then(function (r) {
          snap.meta.voices = r.voices; if (r.settings) snap.settings = r.settings;
          toast('Removed the Scottish and Irish voices.'); render(current, true);
        }).catch(function (err) { toast(err.message, true); rm.disabled = false; });
      };
      wrap.appendChild(h('p', { text: 'Made on your graphics card from recordings of real Scottish and Irish speakers. ' +
        'Replies take about two seconds longer to start than with the other voices. There’s no Irish woman’s voice: the open recordings these come from have none.' }));
      wrap.appendChild(h('div', { class: 'ctl' }, rm));
      return wrap;
    }
    if (!any.available) {
      wrap.appendChild(h('p', { text: any.why }));
      return wrap;
    }
    var st = h('span', { class: 'status' });
    var go = h('button', { class: 'btn primary', type: 'button', text: 'Install' });
    wrap.appendChild(h('p', { text: 'Isla and Callum (Scottish) and Cian (Irish) sound very human, and run on your NVIDIA graphics card. ' +
      any.why + ' Replies take about two seconds longer to start. It downloads in the background; you can keep using the assistant.' }));
    wrap.appendChild(h('div', { class: 'ctl' }, go, st));
    go.onclick = function () {
      go.disabled = true;
      setStatus(st, 'Starting…', '');
      on('accents_progress', function (ev) { setStatus(st, ev.text, ''); });
      rpc('accents_install').then(function (r) {
        snap.meta.voices = r.voices;
        toast('The Scottish and Irish voices are ready.'); render(current, true);
      }).catch(function (err) { setStatus(st, err.message, 'bad'); go.disabled = false; });
    };
    return wrap;
  }

  // the Voice screen's groups, in order: [engine, heading, hint]
  var VOICE_GROUPS = [
    ['kokoro', 'Natural voices', 'The most human-sounding. One download of about 350 MB covers all eight.'],
    ['chatterbox', 'Scottish and Irish', ''],
    ['piper', 'Lighter voices', 'Smaller and quicker to load, but more robotic.']
  ];

  SCREENS.voice = function (page) {
    var status = h('span', { class: 'status' });
    var grids = [];
    on('voice_download', function (ev) {
      if (ev.state === 'warming') setStatus(status, 'Warming up the voice (about half a minute the first time)…', '');
    });
    function voiceItem(v, grid) {
      var usable = v.engine !== 'chatterbox' || v.installed;
      var play = h('button', { class: 'play', type: 'button', title: 'Hear ' + v.name, 'aria-label': 'Hear ' + v.name }, icon('play'));
      var sub = v.accent + ' · ' + v.tone + (!v.installed && v.engine !== 'chatterbox' ? ' · ' + v.size_mb + ' MB' : '');
      var item = h('div', { class: 'voice', role: 'radio', tabindex: usable ? '0' : '-1', 'aria-disabled': String(!usable),
                            'aria-checked': String(val('voice.tts_voice') === v.id) },
        h('div', { class: 'who' }, h('b', { text: v.name }), h('span', { text: sub })), usable ? play : null);
      play.onclick = function (e) { e.stopPropagation(); play.classList.add('busy'); preview(v.id, status, play).then(function () { play.classList.remove('busy'); render(current, true); }); };
      function choose() {
        if (!usable || val('voice.tts_voice') === v.id) return;
        grids.forEach(function (g) { g.querySelectorAll('.voice').forEach(function (x) { x.setAttribute('aria-checked', String(x === item)); }); });
        save({ 'voice.tts_voice': v.id });
        if (!v.installed || v.engine === 'chatterbox') { play.classList.add('busy'); preview(v.id, status, play).then(function () { play.classList.remove('busy'); }); }
      }
      item.onclick = choose;
      item.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } };
      grid.appendChild(item);
    }
    var body = h('div', { class: 'row stack' });
    VOICE_GROUPS.forEach(function (g) {
      var list = snap.meta.voices.filter(function (v) { return v.engine === g[0]; });
      if (!list.length) return;
      var grid = h('div', { class: 'voices', role: 'radiogroup', 'aria-label': g[1] });
      grids.push(grid);
      list.forEach(function (v) { voiceItem(v, grid); });
      var hint = g[0] === 'chatterbox' ? accentHint(list) : h('p', { class: 'group-hint', text: g[2] });
      body.appendChild(h('div', { class: 'voice-group' }, h('h3', { text: g[1] }), hint, grid));
    });
    body.appendChild(h('div', { class: 'ctl' }, status));
    var hear = h('button', { class: 'btn', type: 'button', text: 'Play' });
    hear.onclick = function () { preview(val('voice.tts_voice'), status, hear); };
    cleanups.push(function () { rpc('voice_stop').catch(function () {}); });
    append(page, card('Voice', body));
    append(page, card('How it sounds',
      row('Speed', null, slider('voice.speed', 0.6, 1.6, 0.05, function (v) { return v.toFixed(2) + '×'; })),
      row('Pitch', null, slider('voice.pitch', -4, 4, 1, function (v) { return (v > 0 ? '+' : '') + v; })),
      row('Volume', null, slider('voice.volume', 0, 1, 0.05, function (v) { return Math.round(v * 100) + '%'; })),
      row('Hear it', 'With the speed, pitch and volume above.', h('div', { class: 'ctl' }, hear))));
    if (String(val('voice.tts_voice')).indexOf('cbx:') === 0) {
      append(page, note('Speed and pitch don’t change the Scottish and Irish voices; volume does.'));
    }
    append(page, card('Replies',
      row('Reply with', 'Voice: speaks when you talked to it. Text: never speaks; replies show on screen. ' +
          'Both: speaks a short line and puts the answer on a card. Also by voice: “just text me”, “talk to me again”.',
        seg('voice.reply', [['voice', 'Voice'], ['text', 'Text'], ['both', 'Both']])),
      row('Also when I type', 'Speaks replies to typed commands too (not in Text).', toggle('voice.always_speak')),
      row('Keep listening after a reply', 'For a quick follow-up without the shortcut. 0 turns it off.',
        slider('voice.follow_up_s', 0, 10, 1, function (v) { return v ? v + ' s' : 'Off'; }))));
  };

  var STYLE_INFO = {
    nebula: ['Nebula', 'Soft drifting cloud'], shapeshifter: ['Shapeshifter', 'Turns into task icons'],
    helix: ['Helix', 'Two strands, alive'], crystal: ['Crystal', 'A gem traced in light'], dot: ['Minimal dot', 'Barely there']
  };
  var PRESETS = [['#38E1FF', 'Cyan'], ['#9B7BFF', 'Violet'], ['#3FF2B0', 'Mint'], ['#FF6FAE', 'Pink'], ['#FFC857', 'Gold'], ['#EEF2FF', 'White']];

  SCREENS.orb = function (page) {
    var big = h('canvas', { 'aria-hidden': 'true' });
    var o = function (k) { return val('orb.' + k); };
    var bigR = orb(big, { style: o('style'), accent: o('resting_colour'), stateColours: o('state_colours'),
                          shapeShift: o('shape_shift'), backdrop: false, scale: 0.85, performance: 'max', idleFps: 60 });
    var states = [['idle', 'Idle'], ['listening', 'Listening'], ['thinking', 'Thinking'], ['speaking', 'Speaking'],
                  ['confirm', 'Confirm'], ['error', 'Error'], ['done', 'Done']];
    var stateSeg = h('div', { class: 'seg', role: 'radiogroup' });
    states.forEach(function (s) {
      var b = h('button', { type: 'button', role: 'radio', 'aria-checked': String(s[0] === 'idle'), text: s[1] });
      b.onclick = function () {
        stateSeg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-checked', String(x === b)); });
        bigR.setState(s[0]);
        bigR.setShape(o('shape_shift') ? (s[0] === 'confirm' ? 'shield' : s[0] === 'done' ? 'check' : 'orb') : 'orb');
      };
      stateSeg.appendChild(b);
    });
    var shapeSeg = h('div', { class: 'seg', role: 'radiogroup' });
    ['orb', 'play', 'mail', 'search'].forEach(function (s) {
      var b = h('button', { type: 'button', role: 'radio', 'aria-checked': String(s === 'orb'), text: s[0].toUpperCase() + s.slice(1),
                            disabled: !o('shape_shift') || null });
      b.onclick = function () { shapeSeg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-checked', String(x === b)); }); bigR.setShape(s); };
      shapeSeg.appendChild(b);
    });
    append(page, card(null, h('div', { class: 'row' }, h('div', { class: 'preview-stage' },
      h('div', { class: 'preview-orb' }, big),
      h('div', { class: 'preview-side' }, h('b', { text: 'Preview' }), h('span', { class: 'status', text: 'Try each state and shape. This is how it looks on your desktop, only bigger.' }),
        stateSeg, shapeSeg)))));

    var grid = h('div', { class: 'styles', role: 'radiogroup' });
    Object.keys(STYLE_INFO).forEach(function (s) {
      var c = h('canvas', { 'aria-hidden': 'true' });
      var item = h('div', { class: 'style-card', role: 'radio', tabindex: '0', 'aria-checked': String(o('style') === s) },
        c, h('b', { text: STYLE_INFO[s][0] }), h('span', { text: STYLE_INFO[s][1] }));
      orb(c, { style: s, accent: o('resting_colour'), backdrop: false, scale: 0.9, shapeShift: false, performance: 'balanced', idleFps: 24 });
      function choose() {
        if (o('style') === s) return;
        grid.querySelectorAll('.style-card').forEach(function (x) { x.setAttribute('aria-checked', String(x === item)); });
        bigR.setStyle(s);
        save({ 'orb.style': s });
      }
      item.onclick = choose;
      item.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } };
      grid.appendChild(item);
    });
    append(page, card('Style', h('div', { class: 'row stack' }, grid)));

    // colours
    var sw = h('div', { class: 'swatches', role: 'radiogroup' });
    function pickResting(hex) {
      sw.querySelectorAll('.swatch').forEach(function (x) { x.setAttribute('aria-checked', String(x.dataset.hex === hex)); });
      bigR.setAccent(hex);
      save({ 'orb.resting_colour': hex });
    }
    var isPreset = PRESETS.some(function (p) { return p[0] === o('resting_colour'); });
    PRESETS.forEach(function (p) {
      var b = h('button', { class: 'swatch', type: 'button', role: 'radio', title: p[1], 'aria-label': p[1], 'data-hex': p[0],
                            style: 'background:' + p[0], 'aria-checked': String(o('resting_colour') === p[0]) });
      b.onclick = function () { pickResting(p[0]); };
      sw.appendChild(b);
    });
    var custom = h('input', { type: 'color', value: (o('resting_colour') || '#38E1FF').toLowerCase(), 'aria-label': 'Custom colour' });
    custom.onchange = function () { pickResting(custom.value.toUpperCase()); };
    custom.oninput = function () { bigR.setAccent(custom.value); };
    sw.appendChild(h('span', { class: 'swatch custom', role: 'radio', title: 'Your own colour', 'data-hex': isPreset ? '' : o('resting_colour'),
                               'aria-checked': String(!isPreset) }, custom));

    var warn = h('span', { class: 'status warn' });
    function checkColours() {
      var close = M.closeInBrightness(o('state_colours'), def('orb.state_colours'));
      warn.textContent = close.length ? close.map(function (p) { return cap(p.a) + ' and ' + p.b; }).join(', ') +
        ' are about as bright as each other, so colour-blind users may not tell them apart.' : '';
    }
    var states4 = h('div', { class: 'state-colours' });
    ['thinking', 'confirm', 'error', 'done'].forEach(function (s) {
      var dot = h('i', { style: 'background:' + o('state_colours')[s] });
      var input = h('input', { type: 'color', value: o('state_colours')[s].toLowerCase(), 'aria-label': cap(s) + ' colour' });
      input.oninput = function () { dot.style.background = input.value; };
      input.onchange = function () {
        var ch = {}; ch['orb.state_colours.' + s] = input.value.toUpperCase();
        save(ch).then(function () { bigR.stateColours[s] = input.value; checkColours(); });
      };
      dot.appendChild(input);
      states4.appendChild(h('label', {}, dot, cap(s)));
    });
    checkColours();
    append(page, card('Colour',
      row('Resting colour', 'Its colour while idle, listening and speaking.', sw),
      h('div', { class: 'row stack' }, h('div', { class: 'label' }, h('b', { text: 'State colours' }),
        h('span', { text: 'Keep them different in brightness, not just hue.' })), states4, warn)));

    var pos = o('position');
    append(page, card('Size and place',
      row('Size', null, slider('orb.size_px', 48, 112, 4, function (v) { return v + ' px'; })),
      row('Position', o('position') === 'free' ? 'You dragged it somewhere: pick a corner to put it back.' : 'Drag the orb to put it anywhere.',
        seg('orb.position', [['top-left', 'Top left'], ['top-right', 'Top right'], ['bottom-left', 'Bottom left'], ['bottom-right', 'Bottom right']]
          .concat(pos === 'free' ? [['free', 'Where I left it']] : []))),
      row('Follow me between screens', 'Moves to the screen your mouse is on (in the same corner).', toggle('orb.follow_cursor_monitor')),
      row('Opacity', null, slider('orb.opacity', 0.3, 1, 0.05, function (v) { return Math.round(v * 100) + '%'; }))));
    append(page, card('Motion',
      row('Animation', 'Reduced: calmer and slower. Static: still unless something happens.',
        seg('orb.animation', [['full', 'Full'], ['reduced', 'Reduced'], ['static', 'Static']])),
      row('Shape-shift to match tasks', 'Turns into a play button for music, an envelope for email, a shield for Review cards.',
        toggle('orb.shape_shift', function (onNow) { bigR.shapeShift = onNow; if (!onNow) bigR.setShape('orb'); render(current, true); }))));
  };

  SCREENS.box = function (page) {
    var preview = h('div', { style: 'padding:14px 16px;border:1px solid var(--edge);border-radius:' + val('message_box.radius') + 'px;' +
      'max-width:' + val('message_box.max_width') + 'px;font:' + val('message_box.font_size') + 'px/1.45 "' + val('message_box.font') + '", "Segoe UI", sans-serif;' +
      'background:' + (val('message_box.style') === 'minimal' ? 'transparent' : val('message_box.style') === 'solid' ? '#101520' : 'rgba(23,28,38,.82)') + ';color:#ECEFF5' },
      h('div', { style: 'color:#9AA3B5', text: 'Open Spotify and play some jazz' }), h('div', { text: 'Playing jazz on Spotify. ✓' }));
    append(page, card('Preview', h('div', { class: 'row', style: 'background:linear-gradient(135deg,#29425f,#8a6a52);border-radius:0 0 12px 12px' }, preview)));
    var redraw = function () { render(current, true); };
    append(page, card('Look',
      row('Style', null, seg('message_box.style', [['glass', 'Glass'], ['solid', 'Solid'], ['minimal', 'Minimal']], redraw)),
      row('Theme', null, seg('message_box.theme', [['system', 'Follow Windows'], ['dark', 'Dark'], ['light', 'Light']])),
      row('Font', null, select('message_box.font', snap.meta.fonts.map(function (f) { return [f, f]; }), redraw)),
      row('Text size', null, slider('message_box.font_size', 11, 20, 1, function (v) { return v + ' px'; })),
      row('Corner roundness', null, slider('message_box.radius', 0, 24, 1, function (v) { return v + ' px'; })),
      row('Maximum width', null, slider('message_box.max_width', 260, 560, 10, function (v) { return v + ' px'; }))));
    append(page, card('Behaviour',
      row('Where it opens', null, seg('message_box.anchor', [['beside-orb', 'Beside the orb'], ['above-orb', 'Above the orb']])),
      row('Hide after', 'How long a reply stays up. It never hides while your mouse is over it.',
        slider('message_box.auto_hide_s', 0, 30, 1, function (v) { return v ? v + ' s' : 'Never'; }))));
  };

  var PRESET_INFO = {
    calm: ['Calm', 'Done. Your music’s playing.'], dry: ['Dry wit', 'Jazz, then. Bold choice for a Tuesday.'],
    upbeat: ['Upbeat', 'You got it! Jazz is on!'], business: ['Strictly business', 'Playing jazz.']
  };
  SCREENS.personality = function (page) {
    var grid = h('div', { class: 'voices', role: 'radiogroup' });
    Object.keys(PRESET_INFO).forEach(function (p) {
      var item = h('div', { class: 'voice', role: 'radio', tabindex: '0', 'aria-checked': String(val('personality.preset') === p) },
        h('div', { class: 'who' }, h('b', { text: PRESET_INFO[p][0] }), h('span', { text: '“' + PRESET_INFO[p][1] + '”' })));
      function choose() {
        grid.querySelectorAll('.voice').forEach(function (x) { x.setAttribute('aria-checked', String(x === item)); });
        save({ 'personality.preset': p });
      }
      item.onclick = choose;
      item.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } };
      grid.appendChild(item);
    });
    var tweak = h('textarea', { rows: 3, maxlength: 300, placeholder: 'e.g. Call my sister Sam. Use British spelling. Never use exclamation marks.' });
    tweak.value = val('personality.custom') || '';
    tweak.onchange = function () { save({ 'personality.custom': tweak.value }); };
    append(page, card('Tone', h('div', { class: 'row stack' }, grid)));
    append(page, card('Details',
      row('How much it says', null, seg('personality.verbosity', [['minimal', 'Minimal'], ['brief', 'Brief'], ['detailed', 'Detailed']])),
      row('What it calls you', 'Leave blank and it won’t use a name.', text('personality.address_as', 'e.g. Sam', 40)),
      h('div', { class: 'row stack' }, h('div', { class: 'label' }, h('b', { text: 'Anything else' }),
        h('span', { text: 'A note in your own words. Used when Claude replies.' })), tweak)));
    append(page, note('Built-in commands always answer briefly. The tone shapes Claude’s replies.'));
  };

  SCREENS.brain = function (page) {
    var m = snap.meta;
    var status = h('span', { class: 'status' });
    function showStatus() {
      var eff = m.brain_effective;
      setStatus(status, eff === 'router+claude' ? 'Using built-in commands, then Claude.' :
        (val('brain.mode') === 'router+claude' ? 'Built-in commands only until you add a key.' : 'Built-in commands only: offline, no cost.'),
        eff === 'router+claude' ? 'ok' : '');
    }
    showStatus();
    var keyInput = h('input', { type: 'password', placeholder: m.has_api_key ? '•••••••••••• saved' : 'sk-ant-…', autocomplete: 'off', spellcheck: 'false', 'aria-label': 'API key' });
    var keyStatus = h('span', { class: 'status' });
    var saveKey = h('button', { class: 'btn primary', type: 'button', text: 'Save key' });
    var removeKey = h('button', { class: 'btn danger', type: 'button', text: 'Remove', hidden: !m.has_api_key || null });
    saveKey.onclick = function () {
      if (!keyInput.value.trim()) { keyInput.focus(); return; }
      saveKey.disabled = true;
      setStatus(keyStatus, 'Checking it with Anthropic…', '');
      rpc('api_key_set', { key: keyInput.value }).then(function (r) {
        keyInput.value = ''; m.has_api_key = r.has_api_key; m.brain_effective = r.brain_effective;
        keyInput.placeholder = '•••••••••••• saved'; removeKey.hidden = false;
        setStatus(keyStatus, r.checked ? 'It works. Saved in Windows Credential Manager.' :
          'Saved, but I couldn’t reach Anthropic to check it. It’ll be tried on your next request.', r.checked ? 'ok' : 'warn');
        showStatus();
      }).catch(function (err) { setStatus(keyStatus, err.message, 'bad'); }).then(function () { saveKey.disabled = false; });
    };
    keyInput.onkeydown = function (e) { if (e.key === 'Enter') saveKey.click(); };
    removeKey.onclick = function () {
      if (!confirm('Remove your API key from this PC?')) return;
      rpc('api_key_delete').then(function (r) {
        m.has_api_key = r.has_api_key; m.brain_effective = r.brain_effective;
        keyInput.placeholder = 'sk-ant-…'; removeKey.hidden = true;
        setStatus(keyStatus, 'Removed.', ''); showStatus();
      }).catch(function (err) { setStatus(keyStatus, err.message, 'bad'); });
    };
    append(page, card('Mode',
      row('How it thinks', null, seg('brain.mode', [['router-only', 'Built-in only'], ['router+claude', 'Built-in + Claude']],
        function () { rpc('snapshot').then(function (s) { snap = s; m = s.meta; showStatus(); }); })),
      h('div', { class: 'row' }, status)));
    append(page, card('Your Anthropic API key',
      row('API key', 'Stored only in Windows Credential Manager, never in a file. Get one at console.anthropic.com.',
        h('div', { class: 'ctl' }, keyInput, saveKey, removeKey)),
      h('div', { class: 'row' }, keyStatus)));
    var capInput = h('input', { type: 'number', min: 1, max: 1000, step: 1, value: val('brain.monthly_cap_gbp') == null ? '' : val('brain.monthly_cap_gbp'), placeholder: 'None', 'aria-label': 'Monthly cap in pounds' });
    capInput.onchange = function () { save({ 'brain.monthly_cap_gbp': capInput.value === '' ? null : +capInput.value }); };
    append(page, card('Models and spending',
      row('Model', 'Fast and low-cost for most requests.', select('brain.model', [['claude-haiku-5-5', 'Claude Haiku 5.5'], ['claude-sonnet-5-5', 'Claude Sonnet 5.5']])),
      row('Step up for hard requests', 'Lets it use a stronger model when a request needs it.', toggle('brain.allow_escalation')),
      row('Stronger model', null, select('brain.escalation_model', [['claude-sonnet-5-5', 'Claude Sonnet 5.5'], ['claude-opus-5-5', 'Claude Opus 5.5']])),
      row('Monthly spending cap', 'Locked: only changeable here. You’ll get a warning at 80%.', h('div', { class: 'ctl' }, h('span', { text: '£' }), capInput)),
      row('This month', 'An estimate from token counts. console.anthropic.com has the exact bill.',
        h('span', { class: 'value', text: spendText(m.usage) }))));
    append(page, note('What Claude sees: what you asked, the last few turns, how your screens are laid out, the titles of open windows and a short clipboard preview, ' +
      'with email addresses, card and phone numbers and keys taken out. Your saved personal ' +
      'details are never sent, only which ones you have. It sees your screen only when it needs to look, and the picture isn’t kept.'));
  };

  function spendText(u) {
    if (!u || !u.requests) return 'Nothing yet';
    var text = '£' + (u.gbp < 0.01 ? '0.01' : u.gbp.toFixed(2)) + ' so far, ' + u.requests + (u.requests === 1 ? ' request' : ' requests');
    if (u.searches) text += ', ' + u.searches + (u.searches === 1 ? ' web search' : ' web searches');
    return text;
  }

  SCREENS.monitors = function (page) {
    var mons = snap.meta.monitors || [];
    var aliases = Object.assign({}, val('monitors.aliases') || {});
    var nameOf = function (dev) { return Object.keys(aliases).find(function (n) { return aliases[n] === dev; }) || ''; };
    var mainDev = val('monitors.main') || (mons.find(function (x) { return x.primary; }) || {}).device;
    var identify = h('button', { class: 'btn', type: 'button', text: 'Show numbers on my screens' });
    identify.onclick = function () { invoke('monitors_identify', { main: val('monitors.main') || mainDev || null }).catch(function (err) { toast(String(err), true); }); };
    var screens = h('div', { class: 'screens' });
    mons.forEach(function (mon) {
      var input = h('input', { type: 'text', value: nameOf(mon.device), placeholder: mon.primary ? 'e.g. laptop' : 'e.g. big screen', maxlength: 30, style: 'width:100%' });
      input.onchange = function () {
        var n = input.value.trim().toLowerCase();
        Object.keys(aliases).forEach(function (k) { if (aliases[k] === mon.device) delete aliases[k]; });
        if (n) aliases[n] = mon.device;
        save({ 'monitors.aliases': aliases });
      };
      var main = h('label', { class: 'status' }, h('input', { type: 'radio', name: 'main', checked: mainDev === mon.device || null,
        onchange: function () { save({ 'monitors.main': mon.device }); } }), ' Main screen');
      screens.appendChild(h('div', { class: 'screen' }, h('span', { class: 'num', text: String(mon.number) }),
        h('span', { class: 'dims', text: mon.w + ' × ' + mon.h + (mon.primary ? ' · Windows main display' : '') }), input, main));
    });
    append(page, card('Your screens',
      h('div', { class: 'row stack' }, h('div', { class: 'ctl' }, identify), screens),
      note(mons.length > 1 ? 'Name them to say things like “move this to the <b>big screen</b>”. 1 is your main screen, then the others from the left.'
                           : 'One screen connected. Plug in another and it shows up here.')));
  };

  SCREENS.safety = function (page) {
    append(page, lockedNote());
    var money = h('input', { type: 'number', min: 0, max: 10000, step: 5, value: val('safety.money_threshold_gbp'), 'aria-label': 'Money threshold' });
    money.onchange = function () { save({ 'safety.money_threshold_gbp': +money.value || 0 }); };
    var bulk = h('input', { type: 'number', min: 1, max: 100, step: 1, value: val('safety.bulk_limit'), 'aria-label': 'Bulk limit' });
    bulk.onchange = function () { save({ 'safety.bulk_limit': +bulk.value || 1 }); };
    append(page, card('Checks',
      row('Ask before spending over', 'Any payment above this needs your click on a Review card.', h('div', { class: 'ctl' }, h('span', { text: '£' }), money)),
      row('Ask before acting on more than', 'Files, emails or items at once.', h('div', { class: 'ctl' }, bulk, h('span', { text: 'items' }))),
      row('Admin commands', 'Things that need administrator rights.', seg('safety.admin_commands', [['off', 'Never'], ['ask', 'Ask every time']])),
      row('Confirm with', 'How you approve a Review card.', seg('safety.confirm_method', [['click', 'A click'], ['hotkey', 'Click or shortcut']]))));
    append(page, note('<b>Always on:</b> Review cards for sending, paying, deleting and submitting forms can’t be turned off.'));
  };

  SCREENS.vault = function (page) {
    append(page, lockedNote());
    var body = h('div', {}, note('Loading…'));
    append(page, body);
    rpc('vault_load').then(function (data) { body.innerHTML = ''; vaultForm(body, data); })
      .catch(function (err) {
        body.innerHTML = '';
        var clear = h('button', { class: 'btn danger', type: 'button', text: 'Clear the vault' });
        clear.onclick = function () { if (confirm('Delete everything in the vault?')) rpc('vault_clear').then(function () { render(current, true); }); };
        append(body, card('Personal details', note(escapeHtml(err.message)), h('div', { class: 'row' }, clear)));
      });
  };

  function vaultForm(body, data) {
    var inputs = {};
    var grid = h('div', { class: 'grid2' });
    snap.meta.vault_fields.forEach(function (f) {
      var i = h('input', { type: 'text', value: data.fields[f.key] || '', maxlength: 200, autocomplete: 'off', spellcheck: 'false' });
      inputs[f.key] = i;
      grid.appendChild(h('label', {}, f.label, i));
    });
    var customBox = h('div', {});
    var rows = [];
    function addCustom(item) {
      var l = h('input', { type: 'text', value: item.label || '', placeholder: 'e.g. Library card', maxlength: 40 });
      var v = h('input', { type: 'text', value: item.value || '', maxlength: 200, autocomplete: 'off' });
      var rm = h('button', { class: 'btn ghost', type: 'button', text: 'Remove' });
      var r = h('div', { class: 'custom-row' }, l, v, rm);
      var entry = { l: l, v: v };
      rows.push(entry);
      rm.onclick = function () { rows.splice(rows.indexOf(entry), 1); r.remove(); };
      customBox.appendChild(r);
    }
    data.custom.forEach(addCustom);
    var add = h('button', { class: 'btn ghost', type: 'button', text: '+ Add another detail' });
    add.onclick = function () { if (rows.length < 20) addCustom({}); };
    var status = h('span', { class: 'status' });
    var saveBtn = h('button', { class: 'btn primary', type: 'button', text: 'Save' });
    saveBtn.onclick = function () {
      var fields = {};
      Object.keys(inputs).forEach(function (k) { fields[k] = inputs[k].value; });
      var custom = rows.map(function (r) { return { label: r.l.value, value: r.v.value }; });
      saveBtn.disabled = true;
      rpc('vault_save', { fields: fields, custom: custom }).then(function (r) {
        snap.meta.vault_filled = r.filled;
        setStatus(status, 'Saved, encrypted on this PC.', 'ok');
      }).catch(function (err) { setStatus(status, err.message, 'bad'); }).then(function () { saveBtn.disabled = false; });
    };
    var clear = h('button', { class: 'btn danger', type: 'button', text: 'Clear everything' });
    clear.onclick = function () {
      if (!confirm('Delete everything in the vault? This can’t be undone.')) return;
      rpc('vault_clear').then(function () { render(current, true); toast('Vault cleared'); });
    };
    append(body, card('Personal details', note('For filling in forms. Encrypted on this PC with a key kept in Windows Credential Manager. ' +
      'Claude only ever sees <b>which</b> details exist, never what they are. Leave any blank.'), grid));
    append(body, card('Anything else', customBox, h('div', { class: 'row' }, add)));
    append(body, h('div', { class: 'row', style: 'padding:0 2px' }, clear, h('span', { class: 'spacer', style: 'flex:1' }), status, saveBtn));
  }

  SCREENS.apps = function (page) {
    var engines = snap.meta.search_engines;
    var names = { google: 'Google', bing: 'Bing', duckduckgo: 'DuckDuckGo', brave: 'Brave Search', ecosia: 'Ecosia' };
    var browser = snap.meta.default_browser;
    append(page, card('Apps',
      row('Browser', 'Sites, links and the browser helper use this. “Windows default” is ' + (browser || 'not detected') + '.',
        seg('apps.browser', [['chrome', 'Chrome'], ['edge', 'Edge'], ['default', 'Windows default']])),
      row('Music', '“Play …” without naming an app uses this.', seg('apps.music', [['spotify', 'Spotify'], ['youtube', 'YouTube']])),
      row('Search with', null, select('apps.search_url', Object.keys(engines).map(function (k) { return [engines[k], names[k] || k]; })))));
    append(page, helperCard());
    append(page, note('Email, calendar and password-manager connections come with the Claude update.'));
  };

  /* The browser helper: an extension in your own Chrome or Edge that lets the assistant read and
   * use pages exactly. The browser only lets you add it yourself, so this sets it up and says how. */
  function helperCard() {
    var status = h('span', { class: 'status', role: 'status' });
    var steps = h('ol', { class: 'steps' });
    var go = h('button', { class: 'btn primary', type: 'button', text: 'Set up' });
    var rm = h('button', { class: 'btn', type: 'button', text: 'Remove' });
    var wrap = card('Browser helper',
      h('p', { class: 'note', text: 'Lets the assistant read and use pages in your own Chrome or Edge: exact product ' +
        'details, tabs, scrolling and cookie banners. It only talks to the assistant on this PC. Without it, ' +
        'browsing uses Windows’ accessibility interface, with less detail.' }),
      h('div', { class: 'ctl helper' }, go, rm, status), steps);
    var last = null;
    function show(st) {
      last = st;
      var s = M.helperStatus(st);
      setStatus(status, s.text, s.kind);
      go.textContent = s.step === 'load' ? 'Open the extensions page again' : 'Set up';
      go.hidden = s.step === 'done' || s.step === 'build';
      rm.hidden = !st.installed;
      steps.textContent = '';
      if (s.step !== 'load') return;
      var copy = h('button', { class: 'btn small', type: 'button', text: 'Copy' });
      copy.onclick = function () {
        navigator.clipboard.writeText(st.extension_dir).then(function () { toast('Copied.'); },
          function () { toast('Couldn’t copy it. Select the folder name and copy it yourself.', true); });
      };
      append(steps, [
        h('li', { text: 'In the extensions page that just opened, turn on Developer mode.' }),
        h('li', {}, h('span', { text: 'Click Load unpacked and choose this folder: ' }),
          h('code', { text: st.extension_dir }), copy),
        h('li', { text: 'That’s all: this changes to Connected. Your browser may show a notice about developer-mode extensions; that’s expected.' })]);
    }
    function fail(err) { setStatus(status, err.message, 'bad'); go.disabled = false; rm.disabled = false; }
    go.onclick = function () {
      go.disabled = true;
      setStatus(status, 'Setting up…', '');
      rpc('browser_helper_install').then(function (st) { go.disabled = false; show(st); }).catch(fail);
    };
    rm.onclick = function () {
      rm.disabled = true;
      rpc('browser_helper_remove').then(function (st) {
        rm.disabled = false; show(st);
        toast('Removed. Remove the extension from your browser’s extensions page too.');
      }).catch(fail);
    };
    on('browser_helper', function (ev) {
      if (last) show(Object.assign({}, last, { connected: (ev.status || {}).connected || [] }));
    });
    rpc('browser_helper').then(show).catch(fail);
    return wrap;
  }

  SCREENS.research = function (page) {
    append(page, card('Research',
      row('Proof screenshots', 'Shows each source with the passage it relies on highlighted, so you can check.', toggle('research.proof_screenshots')),
      row('Sources it trusts', null, seg('research.strictness', [['official', 'Official only'], ['official+reference', 'Official + references'], ['community', 'Include community']])),
      row('Sources to agree', 'How many different sites must back an answer before it’s called high confidence.', slider('research.min_sources', 1, 5, 1, String))));
    append(page, note('Research needs Claude. Each web search costs $0.01 on your Anthropic account; questions it already knows are answered without one.'));
  };

  SCREENS.performance = function (page) {
    var sp = snap.meta.speech;
    var boot = h('button', { class: 'switch', role: 'switch', type: 'button', 'aria-checked': 'false', 'aria-label': 'Start with Windows', disabled: true });
    invoke('autostart_get').then(function (onNow) { boot.setAttribute('aria-checked', String(onNow)); boot.disabled = false; });
    boot.onclick = function () {
      var want = boot.getAttribute('aria-checked') !== 'true';
      boot.disabled = true;
      invoke('autostart_set', { enabled: want }).then(function (now) {
        boot.setAttribute('aria-checked', String(now));
        return save({ 'performance.launch_on_boot': now });
      }).catch(function (err) { toast(String(err.message || err), true); }).then(function () { boot.disabled = false; });
    };
    var modes = [['eco', 'Eco', 'Fewer particles, still when idle, speech models unload after 5 min. Best on battery.'],
                 ['balanced', 'Balanced', 'The default. Speech models unload after 30 min idle.'],
                 ['max', 'Max', 'Smoothest orb, speech models always loaded: fastest replies, more memory.']];
    var desc = h('span', { class: 'status' });
    var setDesc = function (m) { desc.textContent = (modes.find(function (x) { return x[0] === m; }) || [])[2] || ''; };
    setDesc(val('performance.mode'));
    append(page, card('Startup', row('Start with Windows', 'Starts quietly in the tray when you sign in.', boot)));
    append(page, card('Performance',
      row('Mode', null, seg('performance.mode', modes.map(function (x) { return [x[0], x[1]]; }), setDesc)),
      h('div', { class: 'row' }, desc),
      row('Keep the speech model loaded', sp && sp.device === 'cuda' ? 'Faster first reply; keeps about 1.2 GB of graphics memory in use.' :
        'Faster first reply, about 300 MB more memory.', toggle('performance.keep_stt_loaded')),
      row('Speech recognition', 'Eco keeps it on the processor to save battery.', h('span', { class: 'value', text: speechText(sp) }))));
  };

  function speechText(sp) {
    if (!sp) return 'Voice is off';
    if (sp.device === 'cuda') return sp.model + ' on your graphics card';
    return sp.model + (sp.second ? ', then ' + sp.second + ' when unsure,' : '') + ' on the processor';
  }

  SCREENS.done = function (page) {
    var c = h('canvas', { 'aria-hidden': 'true' });
    var r = orb(c, { style: val('orb.style'), accent: val('orb.resting_colour'), stateColours: val('orb.state_colours'), backdrop: false, scale: 0.8 });
    setTimeout(function () { r.setState('done'); r.setShape('check'); }, 300);
    setTimeout(function () { r.setState('idle'); r.setShape('orb'); }, 2600);
    append(page, h('div', { class: 'hero' }, c, h('h1', { text: 'You’re all set' }),
      h('p', { text: 'Try a few things now. They run for real, exactly as if you’d typed them.' })));
    var tries = h('div', { class: 'tries' });
    ['Open Calculator', 'Snap it to the left', 'Set a timer for 10 seconds'].forEach(function (t) {
      var st = h('span', { class: 'status', text: 'Try it' });
      var b = h('button', { class: 'try', type: 'button' }, h('q', { text: t }), st);
      b.onclick = function () {
        setStatus(st, 'Running…', '');
        rpc('try', { text: t }).catch(function (err) { setStatus(st, err.message, 'bad'); });
        pendingTry = st;
      };
      tries.appendChild(b);
    });
    on('outcome', function (ev) {
      if (!pendingTry) return;
      setStatus(pendingTry, ev.message, ev.status === 'done' ? 'ok' : 'bad');
      pendingTry = null;
    });
    append(page, card(null, h('div', { class: 'row stack' }, tries)));
    var talk = val('assistant.push_to_talk'), type = val('assistant.type_hotkey');
    append(page, card('Tips', h('div', { class: 'row stack' }, h('ul', { class: 'tips', html:
      '<li>Press <b>' + escapeHtml(talk) + '</b> and talk, or click the orb.</li>' +
      '<li>Press <b>' + escapeHtml(type) + '</b> to type a command.</li>' +
      '<li>Right-click the orb for its menu, including Settings.</li>' +
      '<li>Say things like <b>“talk faster”</b> or <b>“undo that”</b>.</li>' +
      '<li>Safety and personal details can only be changed here, never by voice.</li>' }))));
  };
  var pendingTry = null;

  // ------------------------------------------------------------------ navigation
  function sectionsFor() { return WIZARD ? M.SECTIONS : M.settingsSections(); }
  function info(id) { return M.SECTIONS.find(function (s) { return s.id === id; }); }

  function render(id, keepScroll) {
    cleanups.splice(0).forEach(function (fn) { try { fn(); } catch (e) { /* already gone */ } });
    handlers = {};
    current = id;
    var page = $('page'), scroll = $('main').scrollTop;
    page.innerHTML = '';
    var s = info(id);
    if (id !== 'welcome' && id !== 'done') {
      var head = h('div', { class: 'head' }, h('div', {}, h('h1', { text: s.title }), BLURB[id] ? h('p', { text: BLURB[id] }) : null),
        h('span', { class: 'spacer' }));
      if (!WIZARD && RESETTABLE[id]) {
        var reset = h('button', { class: 'btn ghost', type: 'button', text: 'Reset to defaults' });
        reset.onclick = function () {
          if (!confirm('Put ' + s.title + ' back to the defaults?')) return;
          rpc('reset', { section: RESETTABLE[id] }).then(function (r) { snap.settings = r.settings; toast('Reset'); render(id); })
            .catch(function (err) { toast(err.message, true); });
        };
        head.appendChild(reset);
      }
      page.appendChild(head);
    }
    SCREENS[id](page);
    document.querySelectorAll('.nav button').forEach(function (b) { b.setAttribute('aria-current', b.dataset.id === id ? 'page' : 'false'); });
    $('main').scrollTop = keepScroll ? scroll : 0;
    if (WIZARD) updateWizard();
  }

  var BLURB = {
    assistant: 'What it’s called, how you get its attention, and the shortcuts.',
    mic: 'Pick your microphone and check it hears you clearly.',
    voice: 'How it sounds when it talks back.',
    orb: 'The floating orb: style, colours, size and where it sits.',
    box: 'The little box where replies appear.',
    personality: 'How it talks to you.',
    brain: 'Built-in commands run on this PC for free. Claude handles everything else, with your own API key.',
    monitors: 'Name your screens so you can say “move this to the big screen”.',
    safety: 'When it must stop and ask you first.',
    vault: 'Details it can use to fill in forms for you.',
    apps: 'Which apps it uses for you.',
    research: 'How careful it is when looking things up.',
    performance: 'Startup, speed and memory.'
  };
  // section id -> settings prefix that "Reset to defaults" restores
  var RESETTABLE = { assistant: 'assistant', voice: 'voice', orb: 'orb', box: 'message_box', personality: 'personality',
                     brain: 'brain', monitors: 'monitors', safety: 'safety', apps: 'apps', research: 'research', performance: 'performance' };

  function buildNav() {
    var nav = $('nav');
    M.settingsSections().forEach(function (s) {
      var b = h('button', { type: 'button', 'data-id': s.id }, icon(s.id), h('span', { text: s.short }), s.locked ? icon('lock', 'lock') : null);
      b.onclick = function () { render(s.id); };
      nav.appendChild(b);
    });
    var brand = $('brand-orb');
    orbForever(brand);
  }
  function orbForever(c) {
    var r = new OrbRenderer(c, { style: val('orb.style'), accent: val('orb.resting_colour'), backdrop: false, scale: 0.95, performance: 'eco' });
    r.start();
  }

  // wizard
  function updateWizard() {
    var steps = M.wizardSteps(), i = steps.indexOf(current);
    step = i;
    $('wiz-step').textContent = 'Step ' + (i + 1) + ' of ' + steps.length + ' · ' + info(current).title;
    $('wiz-bar').style.width = ((i + 1) / steps.length * 100) + '%';
    $('wiz-back').hidden = i === 0;
    $('wiz-skip').hidden = i === 0 || i === steps.length - 1;
    $('wiz-skip-all').hidden = i !== 0;
    $('wiz-next').textContent = i === 0 ? 'Get started' : i === steps.length - 1 ? 'Finish' : 'Continue';
  }
  function go(delta) {
    var steps = M.wizardSteps(), i = steps.indexOf(current) + delta;
    if (current === 'welcome' && delta > 0) rpc('complete_setup').catch(function () {});   // seen it: don't open again
    if (i >= steps.length) { finish(); return; }
    render(steps[Math.max(0, i)]);
  }
  function finish() {
    rpc('complete_setup').catch(function () {}).then(function () { T.window.getCurrentWindow().close(); });
  }

  function escapeHtml(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }

  // ------------------------------------------------------------------ start
  if (WIZARD) document.body.classList.add('wizard');
  $('wiz-next').onclick = function () { go(1); };
  $('wiz-skip').onclick = function () { go(1); };
  $('wiz-back').onclick = function () { go(-1); };
  $('wiz-skip-all').onclick = function () { finish(); };
  $('rerun').onclick = function () { location.search = '?wizard=1'; };
  document.addEventListener('keydown', function (e) {
    if (WIZARD && e.key === 'Enter' && e.altKey) { e.preventDefault(); go(1); }
  });

  function boot(tries) {
    rpc('snapshot').then(function (s) {
      snap = s;
      if (!WIZARD) buildNav();
      render(WIZARD ? 'welcome' : (takeGoto() || sessionStorage.getItem('section') || 'welcome'));
    }).catch(function (err) {
      if (tries > 0) { setTimeout(function () { boot(tries - 1); }, 700); return; }
      $('page').innerHTML = '';
      append($('page'), card('Can’t reach the assistant', note(escapeHtml(err.message) + ' Try closing this window and opening Settings again from the tray.')));
    });
  }
  window.addEventListener('beforeunload', function () { if (current && !WIZARD) sessionStorage.setItem('section', current); });
  boot(8);    // the core may still be starting on first run
})();
