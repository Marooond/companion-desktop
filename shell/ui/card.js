// The card window (SPEC Part D, "The card"). It asks the core for the card (only this window may), draws
// it, and asks the shell to size it and show it beside the orb without taking focus. Pictures and proofs
// arrive afterwards. ◀ ▶ step through the last 10 cards; it hides after ~20 s unless pinned, hovered
// or in use from the keyboard. Everything is drawn with textContent: card text is never HTML.
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke, listen = T.event.listen;
  var M = window.CardModel;
  var $ = function (id) { return document.getElementById(id); };

  var got = null;               // {card, pos, total} on show
  var pinned = false, hovered = false, seenAt = null, focused = false, shownAt = 0, hideTimer = null, visible = false;

  // ------------------------------------------------------------------ talking to the core
  var nextId = 1, pending = {};

  function request(method, params) {
    var id = 'c' + Date.now().toString(36) + (nextId++);
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      invoke('core_send', { msg: { cmd: 'card', id: id, method: method, params: params || {} } }).catch(function (err) {
        delete pending[id];
        reject({ message: String(err) });
      });
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject({ message: "The assistant didn't answer. Is it still running?" }); }
      }, 15000);
    });
  }

  listen('core', function (e) {
    var ev = e.payload || {};
    if (ev.ev === 'reply' && pending[ev.id]) {
      var p = pending[ev.id]; delete pending[ev.id];
      if (ev.ok) p.resolve(ev.result); else p.reject(ev.error || { message: 'Something went wrong.' });
      return;
    }
    if (ev.ev === 'card_open') load(null, 0, true);                  // a new card: the newest
    if (ev.ev === 'card_image' && got) {
      var withImg = M.withImage(got.card, ev);
      if (withImg !== got.card) { got.card = withImg; draw(false); }
    }
    if (ev.ev === 'card_proof' && got) {
      var withProof = M.withProof(got.card, ev);
      if (withProof !== got.card) { got.card = withProof; draw(false); }
    }
    if (ev.ev === 'settings' && ev.settings) look(ev.settings.message_box);
    if (ev.ev === 'core_down' || ev.ev === 'core_failed') hide();
  });
  listen('shell', function (e) {                    // the orb was hidden (by you, or for a full-screen app)
    var ev = e.payload || {};
    if (ev.ev === 'visible' && ev.visible === false && visible) {
      clearTimeout(hideTimer);
      visible = false;
      $('card').classList.remove('shown');
    }
  });

  function load(id, step, fresh) {
    request('get', { id: id, step: step || 0 }).then(function (r) {
      if (!r) { if (fresh) hide(); return; }
      if (r.look) look(r.look);
      got = r;
      draw(true, fresh);
    }, function () { if (fresh) hide(); });
  }

  // ------------------------------------------------------------------ look (the message box's)
  function look(mb) {
    if (!mb) return;
    var root = document.documentElement.style;
    root.setProperty('--radius', (mb.radius || 14) + 'px');
    root.setProperty('--font-size', (mb.font_size || 14) + 'px');
    root.setProperty('--font', '"' + (mb.font || 'Inter') + '", "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif');
    document.body.dataset.theme = mb.theme || 'system';
    document.body.dataset.style = mb.style || 'glass';
  }

  // ------------------------------------------------------------------ drawing
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function addRuns(parent, runs) {
    runs.forEach(function (r) {
      parent.appendChild(r.b ? el('b', '', r.text) : r.i ? el('i', '', r.text) : document.createTextNode(r.text));
    });
  }

  function body(parent, text) {
    M.blocks(text).forEach(function (b) {
      if (b.type === 'p') { var p = el('p'); addRuns(p, b.runs); parent.appendChild(p); }
      else {
        var ul = el('ul');
        b.items.forEach(function (runs) { var li = el('li'); addRuns(li, runs); ul.appendChild(li); });
        parent.appendChild(ul);
      }
    });
  }

  function picture(src, state, alt, cls) {
    var box = el('div', 'pic' + (cls ? ' ' + cls : ''));
    var img = M.safeImage(src);
    if (img) {
      var i = el('img');
      i.src = img; i.alt = alt || '';
      box.appendChild(i);
    } else if (state === 'loading') {
      box.classList.add('loading');
      box.setAttribute('aria-label', 'Loading the picture');
    } else {
      return null;
    }
    return box;
  }

  function facts(list) {
    var ul = el('ul', 'facts');
    (list || []).forEach(function (f) {
      var li = el('li');
      if (f.label) { li.appendChild(document.createTextNode(f.label + ' ')); }
      li.appendChild(el('b', '', f.value));
      ul.appendChild(li);
    });
    return ul;
  }

  function drawInfo(c, root) {
    var wrap = el('div', 'info');
    var pic = picture(c.image, c.image_state, c.image_alt || c.title);
    if (pic) wrap.appendChild(pic);
    var text = el('div', 'text');
    body(text, c.body);
    if ((c.facts || []).length) text.appendChild(facts(c.facts));
    wrap.appendChild(text);
    root.appendChild(wrap);
  }

  function drawCompare(c, root) {
    if (c.body) { var v = el('div', 'verdict'); body(v, c.body); root.appendChild(v); }
    var grid = el('div', 'compare');
    grid.style.setProperty('--cols', String(c.items.length));
    c.items.forEach(function (it, k) {
      var box = el('article', 'item');
      var pic = picture(it.image, it.image_state, it.title);
      if (pic) box.appendChild(pic);
      box.appendChild(el('h2', '', it.title));
      var ul = el('ul');
      (it.facts || []).forEach(function (f) { ul.appendChild(el('li', '', M.factText(f))); });
      box.appendChild(ul);
      if (it.note) box.appendChild(el('div', 'note', it.note));
      if (it.link) {
        var b = el('button', 'src-open', 'Open');
        b.type = 'button';
        b.setAttribute('aria-label', 'Open ' + it.title + ' in your browser');
        b.onclick = function () { act('open', { item: k }, 'Opened in your browser.'); };
        box.appendChild(b);
      }
      grid.appendChild(box);
    });
    root.appendChild(grid);
  }

  function drawResearch(c, root) {
    var r = c.research;
    var conf = M.confidence(r.confidence), box = el('div', 'confidence ' + conf.tone);
    box.appendChild(el('span', 'dot'));
    box.appendChild(el('b', '', conf.text + ' confidence'));
    if (r.why) box.appendChild(el('span', 'why', ' · ' + r.why));
    root.appendChild(box);
    if ((r.notes || []).length) {
      var notes = el('ul', 'notes');
      r.notes.forEach(function (n) { notes.appendChild(el('li', '', n)); });
      root.appendChild(notes);
    }
    if ((r.breakdown || []).length) {
      var points = el('ul', 'points');
      r.breakdown.forEach(function (line) {
        var p = M.point(line), li = el('li');
        if (p.inference) li.appendChild(el('span', 'tag', 'inference'));
        li.appendChild(document.createTextNode(p.text));
        points.appendChild(li);
      });
      root.appendChild(points);
    }
    if (r.conflicts) root.appendChild(el('div', 'conflicts', 'Sources disagree: ' + r.conflicts));
    var details = el('details', 'proofs');
    details.open = !!(r.sources || []).length;
    details.appendChild(el('summary', '', (r.sources || []).length ? 'Proof (' + r.sources.length + ')'
      : 'No sources. Treat this answer as unproven.'));
    var list = el('ol', 'sources');
    (r.sources || []).forEach(function (s, i) {
      var li = el('li', 'source' + (s.seen && s.allowed ? '' : ' unchecked'));
      var head = el('div', 'src-head');
      var name = el('div', 'src-name');
      name.appendChild(el('b', '', s.title || M.domain(s.url)));
      name.appendChild(el('span', 'src-domain', M.domain(s.url)));
      head.appendChild(name);
      var kind = M.kind(s.type);
      head.appendChild(el('span', 'chip ' + kind.tone, kind.text));
      var open = el('button', 'src-open', 'Open');
      open.type = 'button';
      open.setAttribute('aria-label', 'Open ' + (s.title || M.domain(s.url)) + ' in your browser');
      open.onclick = function () { act('open', { source: i }, 'Opened in your browser.'); };
      head.appendChild(open);
      li.appendChild(head);
      if (s.passage) li.appendChild(el('blockquote', 'passage', '“' + s.passage + '”'));
      var img = M.safeImage(s.image);
      if (img) {
        var fig = el('figure', 'shot'), pic = el('img');
        pic.src = img;
        pic.alt = s.found ? 'Screenshot of ' + M.domain(s.url) + ' with the passage highlighted'
                          : 'Screenshot of the top of ' + M.domain(s.url);
        fig.appendChild(pic);
        li.appendChild(fig);
      }
      var note = M.proofNote(s);
      if (note.text) li.appendChild(el('div', 'proof-note ' + note.tone, note.text));
      list.appendChild(li);
    });
    details.appendChild(list);
    root.appendChild(details);
  }

  function draw(announce, fresh) {
    var c = got.card;
    var kinds = { info: '', compare: 'Compare', research: 'Research' };
    $('kicker').textContent = kinds[c.kind] || '';
    $('title').textContent = c.kind === 'research' ? c.research.answer : c.title;
    var root = $('body');
    root.textContent = '';
    if (c.kind === 'compare') drawCompare(c, root);
    else if (c.kind === 'research') drawResearch(c, root);
    else drawInfo(c, root);
    $('open').hidden = !c.link;
    $('nav').hidden = got.total <= 1;
    $('pos').textContent = M.position(got);
    $('prev').disabled = got.pos <= 1;
    $('next').disabled = got.pos >= got.total;
    if (announce) {
      $('live').textContent = M.label(c);
      $('status').textContent = '';
      $('card').setAttribute('aria-label', M.label(c));
    }
    fit(fresh);
  }

  // ------------------------------------------------------------------ size, show and hide
  function fit(fresh) {
    var w = M.width(got.card);
    document.body.style.width = w + 'px';
    var card = $('card');
    card.style.maxHeight = 'none';          // its natural height, not the window's current one
    requestAnimationFrame(function () {
      var h = Math.ceil(card.getBoundingClientRect().height) + 16;   // + the shadow margin
      card.style.maxHeight = '';
      invoke('card_fit', { width: w, height: Math.min(h, 720) }).then(function () {
        if (!visible) { visible = true; requestAnimationFrame(function () { $('card').classList.add('shown'); }); }
        if (fresh) { shownAt = Date.now(); seenAt = null; schedule(); }
      }).catch(function () {});
    });
  }

  function schedule() {
    clearTimeout(hideTimer);
    var left = M.hideIn({ shownAt: shownAt, pinned: pinned, hovered: hovered, focused: focused }, Date.now());
    if (left === null) return;
    hideTimer = setTimeout(function () {
      if (M.hideIn({ shownAt: shownAt, pinned: pinned, hovered: hovered, focused: focused }, Date.now()) === 0) hide();
      else schedule();
    }, Math.max(left, 50));
  }

  function hide() {
    clearTimeout(hideTimer);
    visible = false;
    $('card').classList.remove('shown');
    setTimeout(function () { invoke('card_hide').catch(function () {}); }, 150);
  }

  // ------------------------------------------------------------------ buttons and keys
  function act(method, extra, ok) {
    if (!got) return;
    var params = { id: got.card.id };
    for (var k in extra || {}) params[k] = extra[k];
    $('status').textContent = '';
    request(method, params).then(function () { $('status').textContent = ok; },
      function (err) { $('status').textContent = err.message; });
  }

  function step(n) {
    if (!got) return;
    load(got.card.id, n, false);
    shownAt = Date.now(); schedule();
  }

  function togglePin() {
    pinned = !pinned;
    $('pin').setAttribute('aria-pressed', String(pinned));
    $('pin').title = pinned ? 'Unpin (P)' : 'Pin: keep it showing (P)';
    shownAt = Date.now(); schedule();
  }

  $('close').onclick = hide;
  $('pin').onclick = togglePin;
  $('prev').onclick = function () { step(-1); };
  $('next').onclick = function () { step(1); };
  $('open').onclick = function () { act('open', {}, 'Opened in your browser.'); };
  $('copy').onclick = function () { act('copy', {}, 'Copied.'); };

  var card = $('card');
  card.addEventListener('mousemove', function (e) {
    var h = M.hoverAt(seenAt, e.screenX, e.screenY);
    seenAt = h.seen;
    if (h.hovered && !hovered) { hovered = true; schedule(); }
  });
  card.addEventListener('mouseleave', function () { hovered = false; shownAt = Math.max(shownAt, Date.now() - M.HIDE_MS + 4000); schedule(); });
  window.addEventListener('focus', function () { focused = true; schedule(); });
  window.addEventListener('blur', function () { focused = false; shownAt = Math.max(shownAt, Date.now() - M.HIDE_MS + 4000); schedule(); });

  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.altKey || e.metaKey) return;
    var t = e.target && e.target.tagName;
    if (e.key === 'Escape') { e.preventDefault(); hide(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    else if (t === 'BUTTON' || t === 'SUMMARY') return;               // their own Enter/Space
    else if (e.key === 'p' || e.key === 'P') togglePin();
    else if (e.key === 'c' || e.key === 'C') { if (!window.getSelection().toString()) act('copy', {}, 'Copied.'); }
    else if ((e.key === 'o' || e.key === 'O' || e.key === 'Enter') && got && got.card.link) act('open', {}, 'Opened in your browser.');
  });

  load(null, 0, true);
})();
