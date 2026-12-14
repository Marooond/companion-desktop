// The Review & Confirm card window (SPEC Part D). It shows what the core filled in, lets you correct
// it, tick boxes and reveal a masked value, and sends Confirm or Cancel. Only this window may send
// those: the core refuses them from anywhere else, and checks the timing, the version and the page
// again before it presses the form's button.
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke, listen = T.event.listen;
  var M = window.ReviewModel;
  var $ = function (id) { return document.getElementById(id); };

  var card = null, shownAt = 0, editing = false, busy = '', closing = false;
  var revealTimers = {};

  // ------------------------------------------------------------------ talking to the core
  var nextId = 1, pending = {};

  function request(method, params) {
    var id = 'r' + Date.now().toString(36) + (nextId++);
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      invoke('core_send', { msg: { cmd: 'review', id: id, method: method, params: params || {} } }).catch(function (err) {
        delete pending[id];
        reject({ message: String(err) });
      });
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject({ message: "The assistant didn't answer. Is it still running?" }); }
      }, method === 'confirm' ? 30000 : 15000);
    });
  }

  listen('core', function (e) {
    var ev = e.payload || {};
    if (ev.ev === 'reply' && pending[ev.id]) {
      var p = pending[ev.id]; delete pending[ev.id];
      if (ev.ok) p.resolve(ev.result); else p.reject(ev.error || { message: 'Something went wrong.' });
      return;
    }
    if (ev.ev === 'review_open' && !busy) load();         // a new or updated card
    if (ev.ev === 'review_closed' && !busy) close();
    if (ev.ev === 'core_down' || ev.ev === 'core_failed') close();
  });

  function close() {
    if (closing) return;
    closing = true;
    T.window.getCurrentWindow().close();
  }

  function load() {
    request('get').then(function (c) {
      if (!c) return close();
      if (card && c.id === card.id && c.version === card.version) return;
      show(c, '');
    }, function () { close(); });
  }

  // ------------------------------------------------------------------ drawing
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function show(c, message, tone) {
    card = c;
    shownAt = Date.now();
    editing = false;
    $('card').setAttribute('aria-busy', 'false');
    $('kicker').textContent = c.total ? 'Review before paying' : 'Review before submitting';
    $('title').textContent = c.title || 'Web form';
    $('site').textContent = c.site || '';
    document.title = 'Review: ' + (c.title || c.site || 'form');

    var total = $('total');
    total.hidden = !c.total;
    total.textContent = '';
    if (c.total) { total.appendChild(el('small', '', 'Total')); total.appendChild(document.createTextNode(c.total)); }

    var warn = $('warnings');
    warn.textContent = '';
    (c.warnings || []).forEach(function (w) { warn.appendChild(el('li', '', w)); });
    (c.notes || []).forEach(function (n) { warn.appendChild(el('li', 'note', n)); });
    warn.hidden = !warn.children.length;

    drawRows();
    drawBoxes();

    var shot = $('shot');
    shot.hidden = !c.image;
    if (c.image) $('shot-img').src = 'data:image/jpeg;base64,' + c.image;

    $('confirm-label').textContent = M.confirmLabel(c);
    $('hint').textContent = M.hint(c);
    $('edit').textContent = 'Edit';
    $('edit').disabled = !(c.rows || []).some(function (r) { return r.editable; });
    status(message || '', tone);
    tick();
    T.window.getCurrentWindow().setFocus().catch(function () {});
  }

  function drawRows() {
    var body = $('rows').tBodies[0];
    body.textContent = '';
    (card.rows || []).forEach(function (r) {
      var tr = el('tr');
      var name = el('td');
      name.textContent = r.label || '(no label)';
      if (r.required) name.appendChild(el('span', 'req', '*'));
      var val = el('td');
      if (editing && r.editable) val.appendChild(editor(r));
      else {
        var v = el('span', 'value' + (r.value ? '' : ' empty'), r.value || (r.kind === 'password' ? 'hidden' : 'empty'));
        v.id = 'v-' + r.id;
        val.appendChild(v);
        if (r.masked) {
          var eye = el('button', 'icon-btn', '👁');
          eye.type = 'button';
          eye.title = 'Show this value for a few seconds';
          eye.setAttribute('aria-label', 'Show ' + r.label);
          eye.onclick = function () { reveal(r, v); };
          val.appendChild(eye);
        }
      }
      if (r.flag) val.appendChild(el('span', 'flag', r.flag));
      if (r.note) val.appendChild(el('span', 'note', r.note));
      var src = el('td');
      var s = M.source(r.source);
      if (s.text) src.appendChild(el('span', 'chip ' + s.tone, s.text));
      tr.appendChild(name); tr.appendChild(val); tr.appendChild(src);
      body.appendChild(tr);
    });
  }

  function editor(r) {
    var input;
    if ((r.kind === 'select' || r.kind === 'radio') && (r.options || []).length) {
      input = el('select');
      var blank = el('option', '', r.masked ? 'Keep as it is' : '—');
      blank.value = '';
      input.appendChild(blank);
      r.options.forEach(function (o) {
        var opt = el('option', '', o);
        opt.value = o;
        if (!r.masked && o === r.value) opt.selected = true;
        input.appendChild(opt);
      });
    } else {
      input = el('input');
      input.type = 'text';
      input.value = r.masked ? '' : (r.value || '');
      if (r.masked) input.placeholder = r.value + '  (leave blank to keep)';
    }
    input.dataset.field = r.id;
    input.setAttribute('aria-label', r.label);
    return input;
  }

  function drawBoxes() {
    var wrap = $('boxes');
    wrap.textContent = '';
    (card.boxes || []).forEach(function (b) {
      var label = el('label', 'box' + (b.flag && !b.checked && (b.category === 'consent' || b.required) ? ' needs' : ''));
      var cb = el('input');
      cb.type = 'checkbox';
      cb.checked = !!b.checked;
      cb.onchange = function () { setTick(b, cb); };
      var text = el('span', 'text', b.label);
      if (b.required) text.appendChild(el('span', 'req', ' *'));
      if (b.flag) text.appendChild(el('span', 'flag', b.flag));
      label.appendChild(cb); label.appendChild(text);
      wrap.appendChild(label);
    });
  }

  function status(text, tone) {
    var s = $('status');
    s.textContent = text || '';
    s.className = 'status' + (tone ? ' ' + tone : '');
  }

  // Confirm's state, redrawn until the one-second wait is over
  var tickTimer = null;
  function tick() {
    clearTimeout(tickTimer);
    var st = M.confirmState(card, { now: Date.now(), shownAt: shownAt, editing: editing, busy: busy });
    var btn = $('confirm');
    btn.disabled = !st.enabled;
    $('cancel').disabled = !!busy;
    $('edit').disabled = !!busy || !(card && (card.rows || []).some(function (r) { return r.editable; }));
    var hint = $('hint');                       // why Confirm is off, else how to confirm
    hint.textContent = (st.reason && st.reason !== busy) ? st.reason : M.hint(card);
    hint.className = 'hint' + (st.reason && st.reason !== busy ? ' warn' : '');
    if (st.waitMs > 0) tickTimer = setTimeout(tick, st.waitMs + 20);
  }

  // ------------------------------------------------------------------ actions
  function reveal(r, span) {
    request('reveal', { id: card.id, field: r.id }).then(function (res) {
      span.textContent = res.value;
      clearTimeout(revealTimers[r.id]);
      revealTimers[r.id] = setTimeout(function () { span.textContent = r.value; }, 8000);
    }, function (err) { status(err.message, 'bad'); });
  }

  function setTick(b, cb) {
    var ticks = {}; ticks[b.id] = cb.checked;
    apply({}, ticks);
  }

  function apply(edits, ticks) {
    busy = 'Updating the form…';
    status(busy); tick();
    request('apply', { id: card.id, version: card.version, edits: edits, ticks: ticks }).then(function (c) {
      busy = '';
      show(c, 'Updated. Check it, then confirm.', '');
    }, function (err) {
      busy = '';
      status(err.message, 'bad');
      load();
    });
  }

  $('edit').onclick = function () {
    if (!editing) {
      editing = true;
      $('edit').textContent = 'Save changes';
      drawRows();
      status('Change what you need, then press Save changes.');
      var first = document.querySelector('.rows input, .rows select');
      if (first) first.focus();
      tick();
      return;
    }
    var values = {};
    document.querySelectorAll('[data-field]').forEach(function (i) { values[i.dataset.field] = i.value; });
    var changes = M.edits(card, values);
    editing = false;
    $('edit').textContent = 'Edit';
    if (!Object.keys(changes).length) { drawRows(); status(''); tick(); return; }
    apply(changes, {});
  };

  $('cancel').onclick = cancel;
  function cancel() {
    if (busy || !card) return;
    busy = 'Cancelling…';
    request('cancel', { id: card.id }).then(close, close);
  }

  function confirm(held) {
    var st = M.confirmState(card, { now: Date.now(), shownAt: shownAt, editing: editing, busy: busy });
    if (!st.enabled) return;
    busy = 'Sending…';
    status(busy); tick();
    request('confirm', { id: card.id, version: card.version, held: !!held }).then(function (res) {
      if (res && res.changed) {
        busy = '';
        show(res.card, (res.card.warnings || [])[0] || 'The form changed. Check it again.', 'warn');
        return;
      }
      close();                         // the overlay says how it went
    }, function (err) {
      busy = '';
      status(err.message, 'bad');
      tick();
    });
  }

  // Confirm: a click, or a hold when the total is over your limit
  var holdStart = 0, holdRaf = 0;
  function holdFrame() {
    var p = M.holdProgress(Date.now() - holdStart);
    $('confirm-fill').style.transform = 'scaleX(' + p + ')';
    if (p >= 1) { endHold(true); return; }
    holdRaf = requestAnimationFrame(holdFrame);
  }
  function startHold() {
    if (!card || !card.hold || $('confirm').disabled) return;
    holdStart = Date.now();
    holdRaf = requestAnimationFrame(holdFrame);
  }
  function endHold(done) {
    cancelAnimationFrame(holdRaf);
    $('confirm-fill').style.transform = 'scaleX(0)';
    if (holdStart && done) confirm(true);
    holdStart = 0;
  }
  var btn = $('confirm');
  btn.addEventListener('pointerdown', startHold);
  btn.addEventListener('pointerup', function () { if (holdStart) endHold(false); });
  btn.addEventListener('pointerleave', function () { if (holdStart) endHold(false); });
  btn.addEventListener('keydown', function (e) {
    if (card && card.hold && (e.key === ' ' || e.key === 'Enter') && !e.repeat) { e.preventDefault(); startHold(); }
  });
  btn.addEventListener('keyup', function (e) {
    if (card && card.hold && (e.key === ' ' || e.key === 'Enter') && holdStart) endHold(false);
  });
  btn.addEventListener('click', function () { if (card && !card.hold) confirm(false); });

  document.addEventListener('keydown', function (e) {
    var act = M.keyAction(e, card);
    if (act === 'cancel') { e.preventDefault(); if (editing) { editing = false; drawRows(); $('edit').textContent = 'Edit'; status(''); tick(); } else cancel(); }
    else if (act === 'confirm') { e.preventDefault(); confirm(false); }
    else if (act === 'click-only') { e.preventDefault(); status(card && card.hold ? 'Hold the button to send this.' : 'Click the button to confirm.', 'warn'); }
  });

  load();
})();
